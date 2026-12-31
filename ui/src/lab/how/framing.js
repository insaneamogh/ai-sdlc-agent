import { Box3, Matrix4, Vector3 } from 'three';

const side = [-5, 2.4, 4.9];
const eyes = {
  dc: side,
  bldc: side,
  stepper: side,
  servo: [-3, 3.5, 6],
  linear: [2, 3, 6],
  ultrasonic: [3, 4, 5.6],
  camera: [1.3, 2.2, 7],
  lidar: [0, -3.1, 6.6],
  battery: [-3, 2.2, 6.5],
};
const defaultEye = [-1.75, 2.2, 7];
export const eyeFor = (id) => eyes[id] || defaultEye;

// Use the initial camera pose for framing so orbit and zoom survive input changes.
export function fitModel(frame, root, camera, update) {
  camera.updateMatrixWorld();
  const view = camera.matrixWorldInverse.clone(),
    pose = camera.matrixWorld.clone();
  const distance = camera.position.length();
  const bounds = new Box3(),
    transform = new Matrix4(),
    box = new Box3();
  const center = new Vector3(),
    size = new Vector3();
  let previous;
  return (data) => {
    if (data !== previous) {
      previous = data;
      frame.position.setScalar(0);
      frame.scale.setScalar(1);
      frame.updateMatrixWorld(true);
      bounds.makeEmpty();
      // Sweep the full motion envelope for controller traces that can go past the goal.
      let times = data.duration ? [0, 0.2, 0.5, 0.8, 0.999].map((t) => t * data.duration) : [0];
      if (data.intervals) times = data.trace.flatMap((_, i) => (i % 10 ? [] : [i / 100]));
      for (const open of [0, 1])
        for (const t of times) {
          update(data, t, open);
          root.updateMatrixWorld(true);
          root.traverse((o) => {
            if (!o.geometry || !o.visible || o.isPoints) return;
            if (!o.geometry.boundingBox) o.geometry.computeBoundingBox();
            transform.multiplyMatrices(view, o.matrixWorld);
            bounds.union(box.copy(o.geometry.boundingBox).applyMatrix4(transform));
          });
        }
      bounds.getSize(size);
      bounds.getCenter(center).applyMatrix4(pose);
    }
    const height = 2 * distance * Math.tan((camera.fov * Math.PI) / 360);
    const span = Math.min((height * camera.aspect) / size.x, height / size.y);
    const scale = (0.9 * span) / (1 + (0.34 * span * size.z) / distance);
    frame.scale.setScalar(scale);
    frame.position.copy(center).multiplyScalar(-scale);
  };
}
