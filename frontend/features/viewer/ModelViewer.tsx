"use client";

import React, { forwardRef, useEffect, useImperativeHandle, useRef, useState } from "react";
import * as THREE from "three";
import { OrbitControls } from "three/examples/jsm/controls/OrbitControls.js";
import { STLLoader } from "three/examples/jsm/loaders/STLLoader.js";
import { OBJLoader } from "three/examples/jsm/loaders/OBJLoader.js";
import { PLYLoader } from "three/examples/jsm/loaders/PLYLoader.js";
import Stats from "three/examples/jsm/libs/stats.module.js";
import { frameObjectForView } from "@/lib/viewer-framing";

export interface ModelViewerHandle {
  resetView: () => void;
  /** THREE.Mesh объект загруженного скана (null до завершения загрузки) */
  getMesh: () => THREE.Mesh | null;
  /** THREE.PerspectiveCamera активной сцены */
  getCamera: () => THREE.PerspectiveCamera | null;
  /** WebGLRenderer активной сцены */
  getRenderer: () => THREE.WebGLRenderer | null;
  /** Включает/отключает OrbitControls — нужно при drag опорных точек TrimLineDrawer */
  setControlsEnabled: (enabled: boolean) => void;
  /** Bounding box меша в мировых координатах после центрирования (null до загрузки) */
  getBoundingBox: () => THREE.Box3 | null;
  /** Показать/обновить полупрозрачную сферу предпросмотра зоны сглаживания */
  showPreviewSphere: (center: [number, number, number], radius: number) => void;
  /** Скрыть сферу предпросмотра */
  hidePreviewSphere: () => void;
  /**
   * Применить вершинные цвета к мешу (карта асимметрии / тепловая карта).
   * colors — Float32Array длиной N*3 (r,g,b на каждую вершину, [0..1]).
   * Число вершин должно совпадать с geometry.attributes.position.count.
   * Возвращает false если меш ещё не загружен или размеры не совпадают.
   */
  applyVertexColors: (colors: Float32Array) => boolean;
  /** Сбросить вершинные цвета и вернуть стандартный серый материал. */
  clearVertexColors: () => void;
}

interface ModelViewerProps {
  file: File;
  /** Вызывается при клике на поверхность меша; получает [x, y, z] в мировых координатах */
  onMeshClick?: (point: [number, number, number]) => void;
  /** Если true — клик переключается в режим выбора точки (блокирует OrbitControls) */
  pickMode?: boolean;
}

export const ModelViewer = forwardRef<ModelViewerHandle, ModelViewerProps>(
  function ModelViewer({ file, onMeshClick, pickMode = false }, ref) {
  const containerRef = useRef<HTMLDivElement>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  // Refs for reset button + raycasting
  const cameraRef = useRef<THREE.PerspectiveCamera | null>(null);
  const rendererRef = useRef<THREE.WebGLRenderer | null>(null);
  const meshRef = useRef<THREE.Mesh | null>(null);
  const controlsRef = useRef<OrbitControls | null>(null);
  const initialViewRef = useRef<{ position: THREE.Vector3; target: THREE.Vector3 } | null>(null);
  // Bounding box после центрирования (нужен LineHintOverlay)
  const boundingBoxRef = useRef<THREE.Box3 | null>(null);
  const sceneRef = useRef<THREE.Scene | null>(null);
  const previewSphereRef = useRef<THREE.Mesh | null>(null);
  // Callback ref kept current across renders without re-running the effect
  const onMeshClickRef = useRef(onMeshClick);
  onMeshClickRef.current = onMeshClick;
  const pickModeRef = useRef(pickMode);
  pickModeRef.current = pickMode;

  useEffect(() => {
    const container = containerRef.current;
    if (!container || !file) return;

    setLoading(true);
    setError(null);

    // Setup scene
    const scene = new THREE.Scene();
    scene.background = new THREE.Color(0xe8e8ec); // jude-canvas
    sceneRef.current = scene;

    const width = container.clientWidth;
    const height = container.clientHeight || 500;

    const camera = new THREE.PerspectiveCamera(45, width / height, 0.1, 10000);
    cameraRef.current = camera;
    const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true });
    renderer.setSize(width, height);
    // Оптимизация 1.3: ограничиваем pixelRatio = 2 максимум.
    // Устройства с pixelRatio > 2 рендерят в 3x+ больше пикселей без заметного визуального выигрыша.
    renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
    rendererRef.current = renderer;
    
    // Clear container
    while (container.firstChild) {
      container.removeChild(container.firstChild);
    }
    container.appendChild(renderer.domElement);

    let stats: Stats | null = null;
    if (process.env.NODE_ENV === "development") {
      stats = new Stats();
      stats.dom.style.position = "absolute";
      stats.dom.style.top = "0px";
      stats.dom.style.left = "0px";
      container.appendChild(stats.dom);
    }

    // Controls
    const controls = new OrbitControls(camera, renderer.domElement);
    controls.enableDamping = true;
    controls.dampingFactor = 0.08;

    // Lighting
    const ambientLight = new THREE.AmbientLight(0xffffff, 0.5);
    scene.add(ambientLight);

    const dirLight1 = new THREE.DirectionalLight(0xffffff, 1);
    dirLight1.position.set(10, 10, 10);
    scene.add(dirLight1);

    const dirLight2 = new THREE.DirectionalLight(0xffffff, 0.5);
    dirLight2.position.set(-10, -10, -10);
    scene.add(dirLight2);

    // Material
    const material = new THREE.MeshStandardMaterial({
      color: 0xcccccc,
      roughness: 0.6,
      metalness: 0.1,
      side: THREE.DoubleSide
    });

    const objectUrl = URL.createObjectURL(file);
    const extension = file.name.split('.').pop()?.toLowerCase();

    const centerAndAddObject = (object: THREE.Object3D) => {
      // Модель остаётся в координатах файла скана; камера наводится на её центр.
      // Точки кликов уходят на бэкенд без пересчёта (GEO-01).
      scene.add(object);
      const { box, radius, target } = frameObjectForView(object, camera);
      // Bounding box для LineHintOverlay
      boundingBoxRef.current = box.clone();

      controls.target.copy(target);

      // Restrict zoom limits relative to the object's size
      controls.minDistance = radius * 1.2;
      controls.maxDistance = radius * 8;

      controls.update();

      // Save initial view for the reset button
      cameraRef.current = camera;
      controlsRef.current = controls;
      initialViewRef.current = {
        position: camera.position.clone(),
        target: controls.target.clone()
      };

      setLoading(false);
    };

    const addGeometryToScene = (geometry: THREE.BufferGeometry) => {
      // Оптимизация 1.1: Three.js r125+ возвращает BufferGeometry по умолчанию из всех loaders —
      // дополнительных действий не требуется. Проверено на версии: 0.185.1
      //
      // Оптимизация 1.2: пересчёт нормалей выполняется однократно при загрузке геометрии.
      // Гард attributes.normal предотвращает избыточный пересчёт, если binary STL уже 
      // содержит facet normals (типично для сканов из аппаратных сканеров).
      if (!geometry.attributes.normal) {
        geometry.computeVertexNormals();
      }
      const mesh = new THREE.Mesh(geometry, material);
      // Сохраняем ref на mesh для raycasting
      meshRef.current = mesh;
      centerAndAddObject(mesh);
    };

    // ── Raycasting ──────────────────────────────────────────────────────────
    const raycaster = new THREE.Raycaster();
    const mouse = new THREE.Vector2();

    const handleCanvasClick = (event: MouseEvent) => {
      if (!meshRef.current || !onMeshClickRef.current) return;
      const rect = renderer.domElement.getBoundingClientRect();
      mouse.x = ((event.clientX - rect.left) / rect.width) * 2 - 1;
      mouse.y = -((event.clientY - rect.top) / rect.height) * 2 + 1;
      raycaster.setFromCamera(mouse, camera);
      const hits = raycaster.intersectObject(meshRef.current);
      if (hits.length > 0) {
        const p = hits[0].point;
        onMeshClickRef.current([p.x, p.y, p.z]);
      }
    };

    renderer.domElement.addEventListener('click', handleCanvasClick);

    if (extension === 'stl') {
      const loader = new STLLoader();
      loader.load(
        objectUrl,
        addGeometryToScene,
        undefined,
        () => setError("Failed to load STL file")
      );
    } else if (extension === 'ply') {
      const loader = new PLYLoader();
      loader.load(
        objectUrl,
        addGeometryToScene,
        undefined,
        () => setError("Failed to load PLY file")
      );
    } else if (extension === 'obj') {
      const loader = new OBJLoader();
      loader.load(
        objectUrl,
        (object) => {
          object.traverse((child) => {
            if ((child as THREE.Mesh).isMesh) {
              (child as THREE.Mesh).material = material;
              // OBJ loads as a Group; capture the first Mesh so that
              // getMesh(), applyVertexColors() and raycasting work correctly.
              if (!meshRef.current) {
                meshRef.current = child as THREE.Mesh;
              }
            }
          });
          centerAndAddObject(object);
        },
        undefined,
        () => setError("Failed to load OBJ file")
      );
    } else {
      setTimeout(() => {
        setError("Unsupported file format");
        setLoading(false);
      }, 0);
    }

    // Resize handler
    const handleResize = () => {
      if (!container) return;
      const newWidth = container.clientWidth;
      const newHeight = container.clientHeight || 500;
      camera.aspect = newWidth / newHeight;
      camera.updateProjectionMatrix();
      renderer.setSize(newWidth, newHeight);
    };
    window.addEventListener("resize", handleResize);

    // Animation loop
    let animationId: number;
    const animate = () => {
      animationId = requestAnimationFrame(animate);
      controls.update();
      renderer.render(scene, camera);
      stats?.update();
    };
    animate();

    return () => {
      renderer.domElement.removeEventListener('click', handleCanvasClick);
      window.removeEventListener("resize", handleResize);
      cancelAnimationFrame(animationId);
      URL.revokeObjectURL(objectUrl);
      // Cleanup preview sphere
      if (previewSphereRef.current) {
        previewSphereRef.current.geometry.dispose();
        (previewSphereRef.current.material as THREE.Material).dispose();
        if (previewSphereRef.current.parent) {
          previewSphereRef.current.parent.remove(previewSphereRef.current);
        }
        previewSphereRef.current = null;
      }
      meshRef.current = null;
      cameraRef.current = null;
      rendererRef.current = null;
      sceneRef.current = null;
      renderer.dispose();
      if (stats?.dom && container?.contains(stats.dom)) {
        container.removeChild(stats.dom);
      }
      if (container?.contains(renderer.domElement)) {
        container.removeChild(renderer.domElement);
      }
    };
  }, [file]);

  const handleReset = () => {
    if (cameraRef.current && controlsRef.current && initialViewRef.current) {
      cameraRef.current.position.copy(initialViewRef.current.position);
      controlsRef.current.target.copy(initialViewRef.current.target);
      controlsRef.current.update();
    }
  };

  // Экспонируем resetView + геттеры для raycasting через ref.
  useImperativeHandle(ref, () => ({
    resetView: handleReset,
    getMesh: () => meshRef.current,
    getCamera: () => cameraRef.current,
    getRenderer: () => rendererRef.current,
    setControlsEnabled: (enabled: boolean) => {
      if (controlsRef.current) controlsRef.current.enabled = enabled;
    },
    getBoundingBox: () => boundingBoxRef.current,
    showPreviewSphere: (center: [number, number, number], radius: number) => {
      const scene = sceneRef.current;
      if (!scene) return;

      if (!previewSphereRef.current) {
        const geo = new THREE.SphereGeometry(1, 24, 16);
        const mat = new THREE.MeshBasicMaterial({
          color: 0xff8c00,
          transparent: true,
          opacity: 0.18,
          wireframe: true,
        });
        previewSphereRef.current = new THREE.Mesh(geo, mat);
      }

      const sphere = previewSphereRef.current;
      sphere.position.set(center[0], center[1], center[2]);
      sphere.scale.setScalar(radius);

      if (!sphere.parent) {
        scene.add(sphere);
      }
    },
    hidePreviewSphere: () => {
      const sphere = previewSphereRef.current;
      if (sphere?.parent) {
        sphere.parent.remove(sphere);
      }
    },
    applyVertexColors: (colors: Float32Array): boolean => {
      const mesh = meshRef.current;
      if (!mesh) return false;
      const geo = mesh.geometry as THREE.BufferGeometry;
      const vertexCount = geo.attributes.position.count;
      if (colors.length !== vertexCount * 3) return false;

      // Устанавливаем/обновляем атрибут цвета
      if (geo.attributes.color) {
        (geo.attributes.color as THREE.BufferAttribute).array = colors;
        (geo.attributes.color as THREE.BufferAttribute).needsUpdate = true;
      } else {
        geo.setAttribute("color", new THREE.BufferAttribute(colors, 3));
      }

      // Включаем вершинные цвета в материале
      const mat = mesh.material as THREE.MeshStandardMaterial;
      mat.vertexColors = true;
      mat.color.set(0xffffff); // нейтральный белый — не перебивает вершинные цвета
      mat.needsUpdate = true;
      return true;
    },
    clearVertexColors: () => {
      const mesh = meshRef.current;
      if (!mesh) return;
      const geo = mesh.geometry as THREE.BufferGeometry;
      if (geo.attributes.color) {
        geo.deleteAttribute("color");
      }
      const mat = mesh.material as THREE.MeshStandardMaterial;
      mat.vertexColors = false;
      mat.color.set(0xcccccc); // стандартный серый
      mat.needsUpdate = true;
    },
  }), []);

  return (
    <div className="relative w-full overflow-hidden">
      {loading && !error && (
        <div className="absolute inset-0 z-10 flex items-center justify-center bg-jude-canvas/80">
          <p className="text-sm font-medium text-jude-muted">Загрузка модели...</p>
        </div>
      )}
      {error && (
        <div className="absolute inset-0 z-10 flex items-center justify-center bg-jude-error-soft">
          <p className="text-sm font-medium text-jude-error">{error}</p>
        </div>
      )}
      <div ref={containerRef} className="h-full w-full min-h-[500px]" />
    </div>
  );
}
);

ModelViewer.displayName = "ModelViewer";
