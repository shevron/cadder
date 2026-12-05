// The studio server's API (cadder/src/cadder/studio/server.py) and its data.

/** A 4×4 matrix, row-major (cadder's handle matrices). */
export type Matrix = number[][];

export interface ParameterData {
  name: string;
  default: number;
  unit: string;
  range: [number, number] | null;
  description: string;
  value?: number;
}

/** How a part is made (cadder.part.PartKind): what lists it and what the viewer colors it by. */
export type PartKind = "printed" | "cut" | "sheet" | "purchased" | "reference";

export interface PartLabel {
  name: string;
  class: string;
  kind: PartKind;
  description: string;
  fields: Record<string, unknown>;
}

export interface ProjectData {
  name: string;
  parts: (PartLabel & { id: string })[];
  assemblies: { name: string; description: string; parameters: ParameterData[] }[];
  settings: { bed_mm: [number, number]; height_mm: number | null };
}

export interface NodeData {
  name: string;
  path: string;
  kind: "part" | "assembly";
  component: string;
  class: string;
  placement: Matrix;
  color?: string | null;
  description?: string;
  part?: string;
  children?: NodeData[];
}

export interface JointData {
  type: "Fixed" | "Revolute" | "Slider";
  offset: number;
  angle: number;
  aligned: boolean;
  value?: number;
  limits?: [number, number] | null;
}

export interface ConnectionData {
  assembly: string;
  own: { path: string; handle: string };
  target: { path: string; handle: string };
  joint: JointData;
  check: boolean;
  own_frame: Matrix;
  target_frame: Matrix;
}

export interface SceneData {
  name: string;
  description: string;
  parameters: ParameterData[];
  root: NodeData;
  connections: ConnectionData[];
  bom: { part: string; name: string; kind: string; count: number }[];
  problems: string[];
  parts: Record<string, PartLabel>;
}

export interface HandleData {
  name: string;
  kind: string;
  size: number | null;
  symmetric: boolean;
  matrix: Matrix;
  extra: Record<string, number>;
}

export interface PartInfo extends PartLabel {
  id: string;
  data: Record<string, unknown>;
  fields: Record<string, unknown>;
  volume_mm3: number;
  bbox: [number[], number[]];
  source: { module: string | null; file: string | null; line: number | null } | null;
  handles: HandleData[];
  registered: boolean;
  stl: boolean;
  material?: string;
  mass_g?: number;
  fem?: string;
  profile?: string;
  build_direction?: number[];
}

/** A part on a print plate: its footprint's corner at x, y on the bed (mm), turned 90° or not. */
export interface PlacedData {
  part: string; // the part's id
  name: string;
  x: number;
  y: number;
  size: [number, number];
  turned: boolean;
}

/** An assembly's printed parts laid out on print beds (cadder.layout). */
export interface PlatesData {
  bed: [number, number];
  height: number | null; // the largest print height (null: not checked)
  gap: number;
  plates: { setup: string; parts: PlacedData[] }[]; // setup: material and print profile
  too_big: { part: string; name: string; size: [number, number, number] }[];
}

/** What the plates are made with: the assembly, its parameter values, the bed and the gap. */
export interface PlatesQuery {
  name: string;
  values: Record<string, number>;
  bed: [number, number];
  height: number | null;
  gap: number;
}

export interface StatusData {
  generation: number;
  changed: boolean;
}

/** An error from the server: its message (a project error carries the traceback). */
export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
  ) {
    super(message);
  }
}

async function request(url: string, init?: RequestInit): Promise<Response> {
  const response = await fetch(url, init);
  if (!response.ok) {
    let detail = response.statusText;
    try {
      detail = (await response.json()).detail ?? detail;
    } catch {
      // not JSON
    }
    throw new ApiError(String(detail), response.status);
  }
  return response;
}

async function json<T>(url: string, init?: RequestInit): Promise<T> {
  return (await request(url, init)).json() as Promise<T>;
}

export const api = {
  project: () => json<ProjectData>("api/project"),
  assembly: (name: string, values: Record<string, number>) =>
    json<SceneData>(`api/assembly/${encodeURIComponent(name)}?values=${encodeURIComponent(JSON.stringify(values))}`),
  part: (id: string) => json<PartInfo>(`api/part/${encodeURIComponent(id)}`),
  mesh: async (id: string) => decodeMesh(await (await request(`api/part/${encodeURIComponent(id)}/mesh`)).arrayBuffer()),
  plates: (query: PlatesQuery) => json<PlatesData>(platesUrl(query, "plates")),
  status: () => json<StatusData>("api/status"),
  reload: () => json<StatusData>("api/reload", { method: "POST" }),
};

/** Where to download a part's STL (as printed). */
export const stlUrl = (id: string) => `api/part/${encodeURIComponent(id)}/stl`;

/** The plates' JSON ("plates") or their zip ("plates.zip"). */
export function platesUrl(query: PlatesQuery, file: "plates" | "plates.zip"): string {
  const search = new URLSearchParams({
    values: JSON.stringify(query.values),
    bed: query.bed.join("x"),
    gap: String(query.gap),
  });
  if (query.height !== null) search.set("height", String(query.height));
  return `api/assembly/${encodeURIComponent(query.name)}/${file}?${search}`;
}

/** A part's mesh: vertices, triangles, a color palette (r < 0: uncolored) and each triangle's color. */
export interface MeshData {
  positions: Float32Array;
  indices: Uint32Array;
  palette: Float32Array;
  faceColors: Uint16Array;
}

/** Decode the server's binary mesh (scene.mesh_bytes). */
export function decodeMesh(buffer: ArrayBuffer): MeshData {
  const magic = new TextDecoder().decode(new Uint8Array(buffer, 0, 4));
  if (magic !== "CDM1") throw new Error(`not a cadder mesh (${magic})`);
  const [vertices, triangles, colors] = new Uint32Array(buffer, 4, 3);
  let offset = 16;
  const positions = new Float32Array(buffer, offset, vertices * 3);
  offset += vertices * 12;
  const indices = new Uint32Array(buffer, offset, triangles * 3);
  offset += triangles * 12;
  const palette = new Float32Array(buffer, offset, colors * 4);
  offset += colors * 16;
  const faceColors = new Uint16Array(buffer, offset, triangles);
  return { positions, indices, palette, faceColors };
}
