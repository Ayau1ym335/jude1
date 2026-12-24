"use client";

// FN-UIX-02 3D viewer (TSK-UIX-02-U; TD-17, ADR-006 proposed): three.js renders a display LOD
// (jude-mesh/1, display_only) with orbit / pan / zoom, server-provided overlays and picking hints.
//
// - WebGL 2 is required (A-17); without it the viewer shows a message instead (NFR-01).
// - Frames are drawn on demand (camera change, resize), not in a loop, to spare min-spec PCs.
// - A click (not a drag) on the mesh yields a PickHint for `onPickHint`. The hint is not a
//   coordinate of record: the caller sends it to the server and displays the server's answer.
// - With a selection tool (FN-UIX-05, TSK-UIX-05-U) a layer over the canvas takes the pointer:
//   a lasso stroke or brush dabs become `Stroke`s (NDC polygon, the camera's view-projection
//   matrix, and the LOD faces it covers as a preview). The caller has the server resolve them on
//   the full-resolution mesh. `highlightFaces` (LOD face ids) are drawn highlighted.
import { useEffect, useRef, useState, type PointerEvent as ReactPointerEvent } from "react";
import {
  AmbientLight,
  type Camera,
  DirectionalLight,
  BufferGeometry,
  Matrix4,
  Mesh,
  MeshBasicMaterial,
  MeshStandardMaterial,
  type Object3D,
  PerspectiveCamera,
  Scene,
  Vector3,
  WebGLRenderer,
} from "three";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";
import { CSS2DRenderer } from "three/addons/renderers/CSS2DRenderer.js";

import { t } from "../../../i18n";
import type { LoadedLod } from "./lod";
import { type Overlay, buildOverlay } from "./overlays";
import { type Ndc, brushPolygon, facesInPolygon, lassoPolygon, rowMajor } from "./regionSelect";
import { type PickHint, attachBvh, buildGeometry, pickHint } from "./scene";

export type SelectionTool = { kind: "lasso" } | { kind: "brush"; radiusPx: number };

/** One selection stroke: what the server needs, and the LOD faces it covers (preview only). */
export type Stroke = { polygon: Ndc[]; viewProjection: number[]; previewFaces: number[] };

export type ViewerRenderer = {
  setSize(width: number, height: number, updateStyle?: boolean): void;
  setPixelRatio(ratio: number): void;
  render(scene: Scene, camera: Camera): void;
  dispose(): void;
};

export function webgl2Available(): boolean {
  try {
    return document.createElement("canvas").getContext("webgl2") !== null;
  } catch {
    return false;
  }
}

function defaultRenderer(canvas: HTMLCanvasElement): ViewerRenderer | null {
  if (!webgl2Available()) return null;
  return new WebGLRenderer({ canvas, antialias: true });
}

const NO_OVERLAYS: readonly Overlay[] = [];
const CLICK_SLOP_PX = 4; // a click, not a drag: a UI gesture threshold
// theme (globals.css): 3D material in --blood; the selection in --bg stands out on it
const MESH_COLOUR = 0x8a0303;
const HIGHLIGHT_COLOUR = 0xf5f5f7;
const LASSO_STEP_PX = 2; // record a lasso point every 2 px of pointer travel: drawing resolution
const NO_FACES: readonly number[] = [];

type Props = {
  lod: LoadedLod;
  overlays?: readonly Overlay[];
  onPickHint?: (hint: PickHint) => void;
  makeRenderer?: (canvas: HTMLCanvasElement) => ViewerRenderer | null;
  tool?: SelectionTool | null;
  onStroke?: (stroke: Stroke) => void;
  highlightFaces?: readonly number[];
};

type Live = { scene: Scene; camera: PerspectiveCamera; geometry: BufferGeometry; draw: () => void };

function disposeObject(root: Object3D): void {
  root.traverse((obj) => {
    const item = obj as Object3D & {
      geometry?: { dispose(): void };
      material?: { dispose(): void } | { dispose(): void }[];
    };
    item.geometry?.dispose();
    const materials = Array.isArray(item.material)
      ? item.material
      : item.material
        ? [item.material]
        : [];
    materials.forEach((m) => m.dispose());
  });
}

export function Viewer({
  lod,
  overlays = NO_OVERLAYS,
  onPickHint,
  makeRenderer = defaultRenderer,
  tool = null,
  onStroke,
  highlightFaces = NO_FACES,
}: Props) {
  const host = useRef<HTMLDivElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const onPick = useRef(onPickHint);
  const [unsupported, setUnsupported] = useState(false);
  const [bvhReady, setBvhReady] = useState(false);
  const live3d = useRef<Live | null>(null);
  const [sceneVersion, setSceneVersion] = useState(0);

  useEffect(() => {
    onPick.current = onPickHint;
  });

  useEffect(() => {
    const canvas = canvasRef.current;
    const el = host.current;
    if (!canvas || !el) return;
    const renderer = makeRenderer(canvas);
    if (!renderer) {
      setUnsupported(true);
      return;
    }
    const scene = new Scene();
    const geometry = buildGeometry(lod.mesh);
    const mesh = new Mesh(
      geometry,
      new MeshStandardMaterial({ color: MESH_COLOUR, roughness: 0.8, metalness: 0 }),
    );
    mesh.name = "display-lod";
    scene.add(mesh, new AmbientLight(0xffffff, 0.6));
    const camera = new PerspectiveCamera(35, 1, 0.1, 1e5);
    camera.add(new DirectionalLight(0xffffff, 1.2));
    scene.add(camera);
    overlays.forEach((o) => scene.add(buildOverlay(o)));

    // frame the mesh: F_anat +z up, seen from anterior-left and slightly above
    const sphere = geometry.boundingSphere;
    const centre = sphere ? sphere.center.clone() : new Vector3();
    const radius = Math.max(sphere?.radius ?? 1, 1);
    camera.near = radius / 100;
    camera.far = radius * 100;
    camera.up.set(0, 0, 1);
    camera.position.copy(centre).add(new Vector3(2.2 * radius, 1.2 * radius, 0.8 * radius));
    camera.lookAt(centre);

    const labels = new CSS2DRenderer();
    Object.assign(labels.domElement.style, {
      position: "absolute",
      top: "0",
      left: "0",
      pointerEvents: "none",
    });
    el.appendChild(labels.domElement);

    const controls = new OrbitControls(camera, canvas);
    controls.target.copy(centre);
    controls.update();
    const draw = () => {
      renderer.render(scene, camera);
      labels.render(scene, camera);
    };
    controls.addEventListener("change", draw);
    live3d.current = { scene, camera, geometry, draw };

    const resize = () => {
      const w = Math.max(el.clientWidth, 1);
      const h = Math.max(el.clientHeight, 1);
      renderer.setSize(w, h, false);
      labels.setSize(w, h);
      camera.aspect = w / h;
      camera.updateProjectionMatrix();
      draw();
    };
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    resize();
    const observer = typeof ResizeObserver === "undefined" ? null : new ResizeObserver(resize);
    observer?.observe(el);

    let live = true;
    setSceneVersion((v) => v + 1); // a new scene: the highlight is drawn into it again
    attachBvh(geometry)
      .then(() => live && setBvhReady(true))
      .catch(() => undefined); // picking still works without the BVH, only slower

    let down: { x: number; y: number } | null = null;
    const onDown = (e: PointerEvent) => {
      down = { x: e.clientX, y: e.clientY };
    };
    const onUp = (e: PointerEvent) => {
      const start = down;
      down = null;
      if (!start || !onPick.current) return;
      if (Math.hypot(e.clientX - start.x, e.clientY - start.y) > CLICK_SLOP_PX) return;
      const rect = canvas.getBoundingClientRect();
      const ndc = {
        x: ((e.clientX - rect.left) / Math.max(rect.width, 1)) * 2 - 1,
        y: -((e.clientY - rect.top) / Math.max(rect.height, 1)) * 2 + 1,
      };
      const hint = pickHint(mesh, camera, ndc, lod.meta.sha256);
      if (hint) onPick.current(hint);
    };
    canvas.addEventListener("pointerdown", onDown);
    canvas.addEventListener("pointerup", onUp);

    return () => {
      live = false;
      live3d.current = null;
      observer?.disconnect();
      canvas.removeEventListener("pointerdown", onDown);
      canvas.removeEventListener("pointerup", onUp);
      controls.dispose();
      geometry.boundsTree = undefined;
      disposeObject(scene);
      renderer.dispose();
      labels.domElement.remove();
    };
  }, [lod, overlays, makeRenderer]);

  useEffect(() => {
    const view = live3d.current;
    if (!view || highlightFaces.length === 0) return;
    const index = new Uint32Array(highlightFaces.length * 3);
    highlightFaces.forEach((f, i) => index.set(lod.mesh.indices.subarray(f * 3, f * 3 + 3), i * 3));
    const geometry = new BufferGeometry();
    geometry.setAttribute("position", view.geometry.getAttribute("position"));
    geometry.setIndex(Array.from(index));
    const material = new MeshBasicMaterial({
      color: HIGHLIGHT_COLOUR,
      polygonOffset: true,
      polygonOffsetFactor: -1,
      polygonOffsetUnits: -1,
    });
    const highlight = new Mesh(geometry, material);
    highlight.name = "selection-highlight";
    view.scene.add(highlight);
    view.draw();
    return () => {
      view.scene.remove(highlight);
      geometry.setIndex(null);
      geometry.dispose();
      material.dispose();
      view.draw();
    };
  }, [highlightFaces, lod, sceneVersion]);

  if (unsupported) return <p role="alert">{t("viewer.webglUnavailable")}</p>;
  return (
    <div
      ref={host}
      data-faces={lod.meta.faces}
      data-bvh={bvhReady ? "ready" : "building"}
      style={{ position: "relative", width: "100%", height: "100%", minHeight: 320 }}
    >
      <canvas
        ref={canvasRef}
        aria-label={t("viewer.canvasLabel")}
        style={{ display: "block", width: "100%", height: "100%" }}
      />
      {tool !== null && (
        <StrokeLayer
          tool={tool}
          onPolygon={(polygon) => {
            const view = live3d.current;
            if (!view || !onStroke) return;
            view.camera.updateMatrixWorld();
            const m = new Matrix4().multiplyMatrices(
              view.camera.projectionMatrix,
              view.camera.matrixWorldInverse,
            );
            const viewProjection = rowMajor(m.elements);
            const previewFaces = facesInPolygon(
              lod.mesh.positions,
              lod.mesh.indices,
              viewProjection,
              polygon,
            );
            onStroke({ polygon, viewProjection, previewFaces });
          }}
        />
      )}
    </div>
  );
}

type Point = { x: number; y: number };

/** The pointer layer of a selection tool: draws the lasso or the brush and emits polygons. */
function StrokeLayer({ tool, onPolygon }: { tool: SelectionTool; onPolygon: (p: Ndc[]) => void }) {
  const [path, setPath] = useState<Point[]>([]);
  const [cursor, setCursor] = useState<Point | null>(null);
  const drawing = useRef<{ points: Point[]; lastDab: Point | null } | null>(null);

  const at = (e: ReactPointerEvent<SVGSVGElement>) => {
    const rect = e.currentTarget.getBoundingClientRect();
    return {
      p: { x: e.clientX - rect.left, y: e.clientY - rect.top },
      w: Math.max(rect.width, 1),
      h: Math.max(rect.height, 1),
    };
  };
  const dab = (p: Point, w: number, h: number) => {
    if (tool.kind === "brush") onPolygon(brushPolygon(p, tool.radiusPx, w, h));
  };

  return (
    <svg
      data-tool={tool.kind}
      aria-label={t(
        tool.kind === "lasso" ? "viewer.select.lassoLayer" : "viewer.select.brushLayer",
      )}
      style={{ position: "absolute", inset: 0, width: "100%", height: "100%", cursor: "crosshair" }}
      onPointerDown={(e) => {
        e.currentTarget.setPointerCapture?.(e.pointerId);
        const { p, w, h } = at(e);
        drawing.current = { points: [p], lastDab: p };
        setPath([p]);
        dab(p, w, h);
      }}
      onPointerMove={(e) => {
        const { p, w, h } = at(e);
        setCursor(p);
        const d = drawing.current;
        if (!d) return;
        if (tool.kind === "lasso") {
          const last = d.points[d.points.length - 1]!;
          if (Math.hypot(p.x - last.x, p.y - last.y) < LASSO_STEP_PX) return;
          d.points.push(p);
          setPath([...d.points]);
        } else if (d.lastDab && Math.hypot(p.x - d.lastDab.x, p.y - d.lastDab.y) >= tool.radiusPx) {
          d.lastDab = p;
          dab(p, w, h);
        }
      }}
      onPointerUp={(e) => {
        const d = drawing.current;
        drawing.current = null;
        setPath([]);
        if (!d || tool.kind !== "lasso") return;
        const { w, h } = at(e);
        const polygon = lassoPolygon(d.points, w, h);
        if (polygon) onPolygon(polygon);
      }}
      onPointerLeave={() => setCursor(null)}
    >
      {tool.kind === "lasso" && path.length > 1 && (
        <polyline
          points={path.map((p) => `${p.x},${p.y}`).join(" ")}
          fill="none"
          stroke="currentColor"
        />
      )}
      {tool.kind === "brush" && cursor !== null && (
        <circle cx={cursor.x} cy={cursor.y} r={tool.radiusPx} fill="none" stroke="currentColor" />
      )}
    </svg>
  );
}
