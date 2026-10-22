/** Smooth "macchia sfumata": station values interpolated over Italy as an image overlay. */

export type Bounds = { s: number; n: number; w: number; e: number };
export type HeatPoint = { lat: number; lon: number; value: number };
export type RGB = [number, number, number];
export type Outline = {
  type: "Polygon" | "MultiPolygon";
  coordinates: number[][][] | number[][][][];
};

export const ITALY_BOUNDS: Bounds = { s: 35.4, n: 47.2, w: 6.4, e: 18.8 };
export const STEP = 0.025;
const FAR_KM = 80;
const FADE_KM = 40;
const MAX_KM = 160;
const SIGMA_KM = 30;
const KM_PER_DEG = 111;
const ALPHA = 140;
const BLUR_PX = 3;
const GREY: RGB = [160, 160, 160];
const STOPS: [number, RGB][] = [
  [0, [46, 125, 50]],
  [0.6, [46, 125, 50]],
  [0.85, [224, 142, 11]],
  [1.05, [192, 57, 43]],
  [2, [150, 30, 30]],
];

const RAD = Math.PI / 180;

export function mercatorY(lat: number): number {
  return Math.log(Math.tan(Math.PI / 4 + (lat * RAD) / 2));
}

function latOfMercator(y: number): number {
  return ((2 * Math.atan(Math.exp(y)) - Math.PI / 2) * 180) / Math.PI;
}

/** Pixel grid: a column every `step` degrees, rows uniform in Mercator y (aligns with the basemap). */
export function gridShape(b: Bounds, step: number) {
  const width = Math.round((b.e - b.w) / step);
  const yn = mercatorY(b.n);
  const ys = mercatorY(b.s);
  const height = Math.round((width * (yn - ys)) / ((b.e - b.w) * RAD));
  return {
    width,
    height,
    /** Latitude of the centre of row `y` (0 = north). */
    latOfRow: (y: number) => latOfMercator(yn - ((y + 0.5) * (yn - ys)) / height),
    lonOfCol: (x: number) => b.w + (x + 0.5) * step,
  };
}

/** Gaussian-weighted mean of the stations within 160 km; `dmin` is the nearest distance (km). */
export function interpolate(
  points: HeatPoint[],
  lat: number,
  lon: number,
): { value: number | null; dmin: number } {
  const kx = KM_PER_DEG * Math.cos(lat * RAD);
  let sw = 0;
  let sv = 0;
  let dmin = Infinity;
  for (const p of points) {
    const dy = (p.lat - lat) * KM_PER_DEG;
    if (dy > MAX_KM || dy < -MAX_KM) continue;
    const dx = (p.lon - lon) * kx;
    const d2 = dx * dx + dy * dy;
    if (d2 > MAX_KM * MAX_KM) continue;
    const d = Math.sqrt(d2);
    if (d < dmin) dmin = d;
    const w = Math.exp(-d2 / (2 * SIGMA_KM * SIGMA_KM)) + 1e-6 / (d2 + 400);
    sw += w;
    sv += w * p.value;
  }
  return { value: sw > 0 ? sv / sw : null, dmin };
}

/** Green -> amber -> red by value/limit ratio. */
export function colorFor(ratio: number): RGB {
  for (let i = 1; i < STOPS.length; i++) {
    if (ratio <= STOPS[i][0]) {
      const [a, ca] = STOPS[i - 1];
      const [b, cb] = STOPS[i];
      const t = (ratio - a) / (b - a);
      return ca.map((c, k) => c + (cb[k] - c) * t) as RGB;
    }
  }
  return [...STOPS[STOPS.length - 1][1]] as RGB;
}

/** Fade toward grey between 80 and 120 km from the nearest station. */
export function greyBlend(rgb: RGB, dmin: number): RGB {
  const g = Math.max(0, Math.min(1, (dmin - FAR_KM) / FADE_KM));
  return rgb.map((v, j) => v + (GREY[j] - v) * g) as RGB;
}

function fillOutline(ctx: CanvasRenderingContext2D, outline: Outline, b: Bounds, w: number, h: number) {
  const yn = mercatorY(b.n);
  const ys = mercatorY(b.s);
  const polys = (outline.type === "Polygon"
    ? [outline.coordinates]
    : outline.coordinates) as number[][][][];
  ctx.beginPath();
  for (const poly of polys) {
    for (const ring of poly) {
      ring.forEach(([lo, la], j) => {
        const px = ((lo - b.w) / (b.e - b.w)) * w;
        const py = ((yn - mercatorY(la)) / (yn - ys)) * h;
        if (j) ctx.lineTo(px, py);
        else ctx.moveTo(px, py);
      });
      ctx.closePath();
    }
  }
  ctx.fill("evenodd");
}

/** Render the heat image (PNG data URL) covering ITALY_BOUNDS, clipped to the outline. */
export function renderHeat(points: HeatPoint[], limit: number, outline: Outline): string {
  const b = ITALY_BOUNDS;
  const { width: W, height: H, latOfRow, lonOfCol } = gridShape(b, STEP);
  const cv = document.createElement("canvas");
  cv.width = W;
  cv.height = H;
  const ctx = cv.getContext("2d")!;
  const img = ctx.createImageData(W, H);
  const latBand = MAX_KM / KM_PER_DEG;
  for (let y = 0; y < H; y++) {
    const la = latOfRow(y);
    const band = points.filter((p) => Math.abs(p.lat - la) <= latBand);
    for (let x = 0; x < W; x++) {
      const { value, dmin } = interpolate(band, la, lonOfCol(x));
      const c = value === null ? GREY : greyBlend(colorFor(value / limit), dmin);
      const i = (y * W + x) * 4;
      img.data[i] = c[0];
      img.data[i + 1] = c[1];
      img.data[i + 2] = c[2];
      img.data[i + 3] = ALPHA;
    }
  }
  ctx.putImageData(img, 0, 0);
  const blurred = document.createElement("canvas");
  blurred.width = W;
  blurred.height = H;
  const bc = blurred.getContext("2d")!;
  bc.filter = `blur(${BLUR_PX}px)`;
  bc.drawImage(cv, 0, 0);
  ctx.clearRect(0, 0, W, H);
  ctx.drawImage(blurred, 0, 0);
  const mask = document.createElement("canvas");
  mask.width = W;
  mask.height = H;
  fillOutline(mask.getContext("2d")!, outline, b, W, H);
  ctx.globalCompositeOperation = "destination-in";
  ctx.drawImage(mask, 0, 0);
  return cv.toDataURL();
}
