"use client";

// FN-UIX-02 3D viewer (TSK-UIX-02-U; TD-17, ADR-006 proposed): three.js renders a display LOD
// (jude-mesh/1, display_only) with orbit / pan / zoom, server-provided overlays and picking hints.
//
// - WebGL 2 is required (A-17); without it the viewer shows a message instead (NFR-01).
// - Frames are drawn on demand (camera change, resize), not in a loop, to spare min-spec PCs.
// - A click (not a drag) on the mesh yields a PickHint for `onPickHint`. The hint is not a
//   coordinate of record: the caller sends it to the server and displays the server's answer.
import { useEffect, useRef, useState } from "react";
import {
  AmbientLight,
  type Camera,
  DirectionalLight,
  Mesh,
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
import { type PickHint, attachBvh, buildGeometry, pickHint } from "./scene";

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
const MESH_COLOUR = 0xd8c3a5;

type Props = {
  lod: LoadedLod;
  overlays?: readonly Overlay[];
  onPickHint?: (hint: PickHint) => void;
  makeRenderer?: (canvas: HTMLCanvasElement) => ViewerRenderer | null;
};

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
}: Props) {
  const host = useRef<HTMLDivElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const onPick = useRef(onPickHint);
  const [unsupported, setUnsupported] = useState(false);
  const [bvhReady, setBvhReady] = useState(false);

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
    </div>
  );
}
