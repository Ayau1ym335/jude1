// Overlays for the 3D viewer (FN-UIX-02 step 3; TSK-UIX-02-U).
//
// Every overlay is drawn from values the server sent (frames, planes, contours, landmarks,
// zones): this module only turns them into three.js objects and never computes geometry of its
// own. Axes follow F_anat (+x anterior, +y patient-left, +z superior; DS-06) and carry the L/R
// labels from the message resources (NFR-05). Sizes here are display sizes, not measurements.
import {
  BufferGeometry,
  Color,
  DoubleSide,
  Float32BufferAttribute,
  Group,
  Line,
  LineBasicMaterial,
  LineLoop,
  LineSegments,
  Mesh,
  MeshBasicMaterial,
  type Object3D,
  PlaneGeometry,
  Points,
  PointsMaterial,
  Quaternion,
  Vector3,
} from "three";
import { CSS2DObject } from "three/addons/renderers/CSS2DRenderer.js";

import { t } from "../../../i18n";

export type Vec3 = readonly [number, number, number];

export type Overlay =
  | { kind: "axes"; origin: Vec3; length_mm: number }
  | { kind: "plane"; point: Vec3; normal: Vec3; size_mm: number }
  | { kind: "polyline"; points: readonly Vec3[]; closed: boolean }
  | { kind: "points"; points: readonly Vec3[] };

const AXIS_COLOURS = [0xd9534f, 0x5cb85c, 0x428bca]; // x A-P, y M-L, z S-I
const OVERLAY_COLOUR = 0xf0ad4e;

function label(text: string, title: string, at: Vector3): CSS2DObject {
  const el = document.createElement("span");
  el.textContent = text;
  el.title = title;
  el.dataset.overlayLabel = text;
  const obj = new CSS2DObject(el);
  obj.position.copy(at);
  return obj;
}

function axes(origin: Vec3, length: number): Group {
  const group = new Group();
  const o = new Vector3(...origin);
  for (let axis = 0; axis < 3; axis += 1) {
    const dir = new Vector3().setComponent(axis, length);
    const geometry = new BufferGeometry().setFromPoints([o.clone().sub(dir), o.clone().add(dir)]);
    const line = new LineSegments(geometry, new LineBasicMaterial({ color: AXIS_COLOURS[axis] }));
    line.name = `axis-${"xyz"[axis]}`;
    group.add(line);
  }
  // +y is the patient's left in F_anat (DS-06)
  group.add(
    label(
      t("viewer.axisLeft"),
      t("viewer.axisLeftTitle"),
      o.clone().add(new Vector3(0, length, 0)),
    ),
  );
  group.add(
    label(
      t("viewer.axisRight"),
      t("viewer.axisRightTitle"),
      o.clone().add(new Vector3(0, -length, 0)),
    ),
  );
  group.name = "overlay-axes";
  return group;
}

function plane(point: Vec3, normal: Vec3, size: number): Mesh {
  const mesh = new Mesh(
    new PlaneGeometry(size, size),
    new MeshBasicMaterial({
      color: OVERLAY_COLOUR,
      transparent: true,
      opacity: 0.25,
      side: DoubleSide,
      depthWrite: false,
    }),
  );
  const n = new Vector3(...normal).normalize();
  mesh.quaternion.copy(new Quaternion().setFromUnitVectors(new Vector3(0, 0, 1), n));
  mesh.position.set(...point);
  mesh.name = "overlay-plane";
  return mesh;
}

function polyline(points: readonly Vec3[], closed: boolean): Line {
  const geometry = new BufferGeometry();
  geometry.setAttribute("position", new Float32BufferAttribute(points.flat(), 3));
  const material = new LineBasicMaterial({ color: OVERLAY_COLOUR });
  const line = closed ? new LineLoop(geometry, material) : new Line(geometry, material);
  line.name = closed ? "overlay-contour" : "overlay-polyline";
  return line;
}

function points(pts: readonly Vec3[]): Points {
  const geometry = new BufferGeometry();
  geometry.setAttribute("position", new Float32BufferAttribute(pts.flat(), 3));
  const p = new Points(
    geometry,
    new PointsMaterial({ color: new Color(OVERLAY_COLOUR), size: 6, sizeAttenuation: false }),
  );
  p.name = "overlay-points";
  return p;
}

export function buildOverlay(overlay: Overlay): Object3D {
  switch (overlay.kind) {
    case "axes":
      return axes(overlay.origin, overlay.length_mm);
    case "plane":
      return plane(overlay.point, overlay.normal, overlay.size_mm);
    case "polyline":
      return polyline(overlay.points, overlay.closed);
    case "points":
      return points(overlay.points);
  }
}
