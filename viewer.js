// Gradio HTML provides element, props, watch and trigger. Only load local assets.
const find = selector => element.querySelector(selector);
const panel = find("#mesh-preview");
const canvas = find("canvas");
const tools = find(".view-tools");
const views = find("select");
const options = find(".calibration");
const start = find(".calibrate");
const known = find(".reference-row input");
const axes = find(".axes");
const axisSettings = find("#axis-settings");
const dimensions = Array.from(axisSettings.querySelectorAll("input"));
const applyAxes = find(".apply-axes");
const pins = element.querySelectorAll(".pin");
const line = find("line");
const apply = find(".apply");
const message = find(".viewer-error");
let viewer, details, projection, home, current, down;
let points = [];

function warn(text = "") {
  message.textContent = text;
  message.hidden = !text;
}

function draw() {
  const xy = points.map(({point}, i) => {
    viewer.getHotSpotToRef({type: "world", position: point, normal: [0, 1, 0]}, projection);
    const [x, y] = projection.screenPosition;
    pins[i].style.left = x + "px";
    pins[i].style.top = y + "px";
    return [x, y];
  });
  pins.forEach((pin, i) => pin.hidden = !points[i]);
  line.toggleAttribute("hidden", xy.length !== 2);
  xy.forEach(([x, y], i) => {
    line.setAttribute("x" + (i + 1), x);
    line.setAttribute("y" + (i + 1), y);
  });
}

function measure() {
  const distance = points.length === 2
    ? Math.hypot(...points[0].point.map((x, i) => x - points[1].point[i])) : 0;
  find(".distance").textContent = distance ? distance.toFixed(3) + " mm" : points.length ? "Pick B" : "Pick A";
  const factor = known.valueAsNumber / distance;
  const dims = current?.dimensions.map(n => n * factor);
  apply.disabled = !(distance && known.valueAsNumber > 0 && known.valueAsNumber <= 2000 &&
                     Math.max(...dims) >= 1 && Math.max(...dims) <= 1000);
  find(".projection").textContent = !distance || !known.value ? "All dimensions scale together."
    : apply.disabled ? "Enter a positive distance that keeps the longest side within 1–1,000 mm."
    : "New size · " + dims.map(n => n.toFixed(2)).join(" × ") + " mm";
  find(".clear").disabled = !points.length;
  find(".center").disabled = points.length === 2;
  draw();
}

function axisValues() {
  return dimensions.map(input => input.value === "" ? null : input.valueAsNumber);
}

function showDimensions() {
  const targets = axisValues();
  const next = targets.map((value, i) => value ?? current.dimensions[i]);
  let valid = Math.max(...next) >= 1;
  dimensions.forEach((input, i) => {
    const ok = input.validity.valid && next[i] > 0 && next[i] <= 1000;
    input.setAttribute("aria-invalid", String(!ok));
    const delta = (next[i] / current.dimensions[i] - 1) * 100;
    input.nextElementSibling.textContent = !ok ? "Check value" : !input.value ? "Unchanged"
      : current.dimensions[i].toFixed(2) + " · " + (delta > 0 ? "+" : "") + delta.toFixed(2) + "%";
    if (!ok) valid = false;
  });
  applyAxes.disabled = !valid || targets.every(v => v === null);
  find(".axis-confirm output").textContent = valid
    ? "New size · " + next.map(n => n.toFixed(2)).join(" × ") + " mm"
    : "Use positive dimensions up to 1,000 mm. The longest must be at least 1 mm.";
}

function reset(open, editAxes = false) {
  axes.setAttribute("aria-expanded", String(editAxes));
  axes.textContent = editAxes ? "Cancel dimensions" : "Set X, Y, Z";
  axisSettings.hidden = !editAxes;
  if (editAxes) {
    find(".axis-frame").textContent = current.aligned
      ? "Fitted box · X and Y are on the bed. Z is upright."
      : "STL axes · Z is upright. For a tilted box, align it before sizing.";
    dimensions.forEach((input, i) => {
      input.value = "";
      input.placeholder = current.dimensions[i].toFixed(2);
    });
    showDimensions();
  }
  start.setAttribute("aria-expanded", String(open));
  start.textContent = open ? "Cancel calibration" : "Calibrate with two points";
  panel.classList.toggle("picking", open);
  options.hidden = find(".crosshair").hidden = !open;
  known.value = "";
  points = [];
  warn();
  measure();
}

async function pick(x, y) {
  if (options.hidden || points.length === 2) return;
  const selection = points;
  const hit = await details.pick(x, y);
  if (selection !== points || points.length === 2) return;
  if (!hit?.pickedPoint) return warn("Missed the mesh. Choose a point on its surface.");
  if (hit.faceId >= current.originalFaces) return warn("Choose a point outside the added patch.");
  const point = hit.pickedPoint.asArray();
  if (points.length && Math.hypot(...point.map((a, i) => a - points[0].point[i])) <
      Math.max(...current.dimensions) * 0.0001) return warn("Choose two distinct points farther apart.");
  warn();
  points.push({face: hit.faceId, point});
  measure();
}

canvas.addEventListener("pointerdown", e => {
  down = e.isPrimary && e.button === 0 ? [e.clientX, e.clientY] : null;
});
canvas.addEventListener("pointercancel", () => down = null);
canvas.addEventListener("pointerup", e => {
  if (down && Math.hypot(e.clientX - down[0], e.clientY - down[1]) < 4) {
    const rect = canvas.getBoundingClientRect();
    pick(e.clientX - rect.left, e.clientY - rect.top);
  } else {
    views.value = "";
  }
  down = null;
});
start.onclick = () => reset(options.hidden);
axes.onclick = () => reset(false, axisSettings.hidden);
dimensions.forEach(input => input.oninput = showDimensions);
applyAxes.onclick = () => trigger("click", {action: "axes", revision: current.revision, dimensions: axisValues()});
find(".clear").onclick = () => {points = []; warn(); measure();};
find(".center").onclick = () => {
  const rect = canvas.getBoundingClientRect();
  pick(rect.width / 2, rect.height / 2);
};
known.oninput = measure;
apply.onclick = () => trigger("click", {action: "apply", revision: current.revision, points,
                                      reference: known.valueAsNumber});
find(".restore").onclick = () => trigger("click", {action: "reset", revision: current.revision});

views.onchange = () => {
  const camera = details.camera;
  const half = Math.PI / 2;
  const angles = {top: [half, 0.000001], bottom: [half, Math.PI - 0.000001],
                  front: [half, half], back: [-half, half], left: [Math.PI, half], right: [0, half],
                  orbit: [home.alpha, home.beta]};
  camera.inertialAlphaOffset = camera.inertialBetaOffset = camera.inertialRadiusOffset = 0;
  camera.inertialPanningX = camera.inertialPanningY = 0;
  camera.setTarget(home.target.clone());
  [camera.alpha, camera.beta] = angles[views.value];
  camera.radius = home.radius;
  details.markSceneMutated();
};

async function load() {
  const model = props.value ? JSON.parse(props.value) : null;
  current = model;
  reset(false);
  tools.hidden = true;
  find("#sample-preview").hidden = !!model;
  panel.hidden = !model;
  viewer?.dispose();
  viewer = null;
  if (!model) return;
  try {
    const lib = await import(props.viewer_url);
    if (model !== current) return;
    let context;
    const instance = await lib.CreateViewerForCanvas(canvas, {
      engine: "WebGL", clearColor: [0.11, 0.16, 0.17, 1], useRightHandedSystem: true,
      cameraAutoOrbit: {enabled: false}, onInitialized: d => context = d
    });
    if (model !== current) return instance.dispose();
    viewer = instance;
    await viewer.loadModel(model.url);
    if (model !== current) return;
    details = context;
    const camera = details.camera;
    home = {target: camera.target.clone(), alpha: camera.alpha, beta: camera.beta, radius: camera.radius};
    projection = new lib.ViewerHotSpotResult();
    details.scene.onAfterRenderObservable.add(() => {if (points.length) draw();});
    views.value = "";
    find(".restore").hidden = !model.calibrated;
    find(".glb").href = model.url;
    tools.hidden = false;
  } catch (error) {
    if (model === current) {
      warn("3D preview unavailable. Check WebGL support or download the STL to inspect it.");
      console.error(error);
    }
  }
}
watch("value", load);
load();
