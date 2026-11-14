/**
 * GEO-01 (docs/audit/GEOMETRY_ENGINE_AUDIT.md): точки, полученные кликом по
 * модели во viewer, должны быть в координатах файла скана — тех же, что
 * использует бэкенд (метки, линии обрезки, центр коррекции).
 */
import { describe, it } from "node:test";
import assert from "node:assert/strict";
import * as THREE from "three";

import { frameObjectForView } from "../lib/viewer-framing";

/** Скан, смещённый от начала координат, как у типичного сканера. */
const OFFSET = new THREE.Vector3(120, -40, 300);

function offCentreMesh(): THREE.Mesh {
  const geometry = new THREE.SphereGeometry(70, 48, 32);
  geometry.translate(OFFSET.x, OFFSET.y, OFFSET.z);
  return new THREE.Mesh(geometry, new THREE.MeshBasicMaterial());
}

function rayHit(mesh: THREE.Mesh, camera: THREE.Camera, toward: THREE.Vector3) {
  const origin = camera.getWorldPosition(new THREE.Vector3());
  const dir = toward.clone().sub(origin).normalize();
  const hits = new THREE.Raycaster(origin, dir).intersectObject(mesh);
  assert.ok(hits.length > 0, "луч должен попасть в модель");
  return hits[0].point;
}

describe("Viewer framing keeps scan file coordinates (GEO-01)", () => {
  it("кадрирование не сдвигает модель", () => {
    const mesh = offCentreMesh();
    const camera = new THREE.PerspectiveCamera(45, 1, 0.1, 10000);
    frameObjectForView(mesh, camera);
    assert.deepEqual(mesh.position.toArray(), [0, 0, 0]);
  });

  it("точка клика по поверхности совпадает с координатами файла", () => {
    const mesh = offCentreMesh();
    const camera = new THREE.PerspectiveCamera(45, 1, 0.1, 10000);
    frameObjectForView(mesh, camera);

    // Полюс сферы, обращённый к камере (+Z), в координатах файла.
    const filePoint = OFFSET.clone().add(new THREE.Vector3(0, 0, 70));
    const hit = rayHit(mesh, camera, filePoint);

    assert.ok(
      hit.distanceTo(filePoint) < 0.5,
      `клик вернул ${hit.toArray().map((c) => c.toFixed(1))}, ожидалось ${filePoint.toArray()}`
    );
  });

  it("камера смотрит на центр модели", () => {
    const mesh = offCentreMesh();
    const camera = new THREE.PerspectiveCamera(45, 1, 0.1, 10000);
    const framing = frameObjectForView(mesh, camera);

    assert.ok(framing.target.distanceTo(OFFSET) < 1e-6);
    // Радиус описанной сферы bounding box (как и раньше): 70·√3.
    assert.ok(Math.abs(framing.radius - 70 * Math.sqrt(3)) < 1);
    assert.ok(camera.position.distanceTo(OFFSET) > framing.radius * 2.9);
  });
});
