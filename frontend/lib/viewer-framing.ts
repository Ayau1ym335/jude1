import * as THREE from "three";

export interface ViewFraming {
  /** Bounding box объекта в мировых координатах (= координатах файла скана) */
  box: THREE.Box3;
  /** Радиус ограничивающей сферы */
  radius: number;
  /** Точка, на которую смотрит камера (цель OrbitControls) */
  target: THREE.Vector3;
}

/**
 * Наводит камеру на объект: цель — центр bounding box,
 * камера — на расстоянии 3·R по оси +Z от цели.
 *
 * Объект НЕ сдвигается: мировые координаты сцены совпадают с координатами
 * файла скана, поэтому точки кликов (метки, линии обрезки, центр коррекции)
 * передаются на бэкенд без пересчёта (GEO-01).
 */
export function frameObjectForView(
  object: THREE.Object3D,
  camera: THREE.PerspectiveCamera
): ViewFraming {
  object.updateMatrixWorld(true);
  const box = new THREE.Box3().setFromObject(object);
  const target = box.getCenter(new THREE.Vector3());
  const radius = box.getBoundingSphere(new THREE.Sphere()).radius;

  camera.position.set(target.x, target.y, target.z + radius * 3);
  camera.lookAt(target);
  camera.updateMatrixWorld(true);

  return { box, radius, target };
}
