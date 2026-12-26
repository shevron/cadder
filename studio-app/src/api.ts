// The studio server's API (cadder/src/cadder/studio/server.py) and its data.

import { isRecord } from "./guards";

/** A 4×4 matrix, row-major (cadder's handle matrices). */
export type Matrix = [MatrixRow, MatrixRow, MatrixRow, MatrixRow];
type MatrixRow = [number, number, number, number];

export type Vector = [number, number, number]; // x, y, z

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
  downloads: DownloadFormat[];
}

/** A bill of materials (cadder.bom.Bom.to_dict): the assembly's parts with sub-assemblies included. */
export interface BomData {
  assembly: string;
  path: string;
  columns: string[];
  lines: {
    id: string; // the part's id
    ipn: string;
    qty: number;
    name: string;
    description: string;
    kind: PartKind;
    material: string;
    manufacturer: string;
    mpn: string;
    supplier_url: string;
  }[];
  total: number;
}

/** An assembly and its sub-assemblies (cadder.assembly.AssemblyNode). */
export interface AssemblyTreeData {
  name: string;
  path: string;
  assembly: string;
  description: string;
  children: AssemblyTreeData[];
}

export interface ProjectData {
  name: string;
  parts: (PartLabel & { id: string })[];
  assemblies: { name: string; description: string; parameters: ParameterData[] }[];
  root_assembly: string | null; // the assembly that is the whole project, if the project names it
  assembly_trees: AssemblyTreeData[]; // the assemblies no other one holds, as trees (the root's first)
  settings: { bed_mm: [number, number]; height_mm: number | null };
}

/** A file format the server offers for a part or an assembly (cadder.formats). */
export interface DownloadFormat {
  key: string;
  label: string;
  hint: string; // what the file holds
}

interface NodeBase {
  name: string;
  path: string;
  component: string;
  class: string;
  placement: Matrix;
  color?: string | null;
}

export interface PartNode extends NodeBase {
  kind: "part";
  part: string; // the part's id
}

export interface AssemblyNode extends NodeBase {
  kind: "assembly";
  description?: string;
  downloads?: DownloadFormat[]; // (a part's are in its label)
  children: NodeData[];
}

/** A node of a scene: a part or an assembly, placed in the shown assembly's frame. */
export type NodeData = PartNode | AssemblyNode;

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
  boms: Record<string, BomData>; // by node path ("": the assembly's own)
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
  bbox: [Vector, Vector];
  source: { module: string | null; file: string | null; line: number | null } | null;
  handles: HandleData[];
  registered: boolean;
  material?: string;
  mass_g?: number;
  profile?: string;
  build_direction?: number[];
}

/** An assembly's size, mass and materials (scene.assembly_info); reference geometry doesn't count. */
export interface AssemblyInfo {
  bbox: [Vector, Vector] | null; // in the assembly's own frame (null: no geometry)
  mass_g: number | null; // of the parts whose density is known (null: there are none)
  unweighed: number; // how many parts have no known density
  materials: string[];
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

/** One checked criterion of one load case (cadder.fem.runner.Criterion). */
export interface CriterionData {
  name: string;
  case: string;
  value: number;
  limit: number;
  unit: string;
  utilization: number;
  status: string;
  detail: string;
}

/** The latest official FEM result of a part (its result.json), with what changed since. */
export interface FemResultData {
  status: string;
  criteria: CriterionData[];
  checks: { name: string; ok: boolean; detail: string }[];
  notes: string[];
  assumed: string[];
  pictures: string[];
  seconds: number;
  finished: string;
  baseline: { source?: string; finished?: string; status?: string; utilization?: Record<string, number> };
  geometry: string | null;
  stale: string[]; // "spec", "geometry": inputs changed since the run
  report: boolean; // report.md exists
}

/** A part's FEM state (cadder.fem.report.fem_state). */
export interface FemState {
  part: string;
  checked_as: string; // the part whose check applies (the original of a mirror image)
  unchecked: string | null; // why no check applies
  verdict: { verdict: string; date: string; geometry: string | null; stale: string[] } | null;
  result: FemResultData | null;
  geometry_checked: boolean;
  geometry_error?: string;
}

/** The FEM check started from the page (cadder.studio.femjob). */
export interface FemJobData {
  state: "none" | "running" | "finished";
  part?: string;
  step?: string;
  code?: number | null;
  output?: string[];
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

/** What went wrong, in words: a caught value's message. */
export function errorText(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

async function request(url: string, init?: RequestInit): Promise<Response> {
  const response = await fetch(url, init);
  if (!response.ok) {
    let detail: unknown = response.statusText;
    try {
      const answer: unknown = await response.json();
      detail = (isRecord(answer) ? answer.detail : null) ?? detail;
    } catch {
      // not JSON
    }
    throw new ApiError(String(detail), response.status);
  }
  return response;
}

/** The JSON answer of the server at `url`; an ApiError if it fails. */
export async function json<T>(url: string, init?: RequestInit): Promise<T> {
  const response = await request(url, init);
  // oxlint-disable-next-line typescript/no-unsafe-type-assertion -- our own server's answer: its types are declared above
  return (await response.json()) as T;
}

export const api = {
  project: () => json<ProjectData>("api/project"),
  assembly: (name: string, values: Record<string, number>) =>
    json<SceneData>(`api/assembly/${encodeURIComponent(name)}?values=${encodeURIComponent(JSON.stringify(values))}`),
  assemblyInfo: (name: string, values: Record<string, number>, path: string) =>
    json<AssemblyInfo>(
      `api/assembly/${encodeURIComponent(name)}/info?${new URLSearchParams({ values: JSON.stringify(values), path })}`,
    ),
  part: (id: string) => json<PartInfo>(`api/part/${encodeURIComponent(id)}`),
  mesh: async (id: string) =>
    decodeMesh(await (await request(`api/part/${encodeURIComponent(id)}/mesh`)).arrayBuffer()),
  plates: (query: PlatesQuery) => json<PlatesData>(platesUrl(query, "plates")),
  fem: (id: string, geometry: boolean) =>
    json<FemState>(`api/part/${encodeURIComponent(id)}/fem?geometry=${geometry}`),
  femJob: () => json<FemJobData>("api/fem"),
  startFem: (name: string) => json<FemJobData>(`api/fem/${encodeURIComponent(name)}`, { method: "POST" }),
  status: () => json<StatusData>("api/status"),
  reload: () => json<StatusData>("api/reload", { method: "POST" }),
};

/** A file of the server and the name to save it under (its Content-Disposition). */
export async function fetchFile(url: string): Promise<{ name: string; blob: Blob }> {
  const response = await request(url);
  const header = response.headers.get("Content-Disposition") ?? "";
  const encoded = /filename\*=UTF-8''([^;]+)/.exec(header)?.[1];
  const name = encoded ? decodeURIComponent(encoded) : /filename="([^"]*)"/.exec(header)?.[1];
  return { name: name ?? "download", blob: await response.blob() };
}

/** Where to download a part as a file of the format `key`. */
export function partDownloadUrl(id: string, key: string): string {
  return `api/part/${encodeURIComponent(id)}/download/${encodeURIComponent(key)}`;
}

/** A file of a part's official FEM result (a picture, report.md); `version` busts the cache. */
export function femFileUrl(name: string, path: string, version = ""): string {
  const file = path.split("/").map(encodeURIComponent).join("/");
  return `api/fem/${encodeURIComponent(name)}/files/${file}?v=${encodeURIComponent(version)}`;
}

/** The plates' JSON ("plates") or their zip ("plates.zip"). */
export function platesUrl(query: PlatesQuery, file: "plates" | "plates.zip"): string {
  const search = new URLSearchParams({
    values: JSON.stringify(query.values),
    bed: query.bed.join("x"),
    gap: String(query.gap),
  });
  if (query.height !== null) {
    search.set("height", String(query.height));
  }
  return `api/assembly/${encodeURIComponent(query.name)}/${file}?${search}`;
}

/** Where to download an assembly (or its sub-assembly at `path`) as a file of the format `key`. */
export function assemblyDownloadUrl(name: string, key: string, values: Record<string, number>, path: string): string {
  const search = new URLSearchParams({ values: JSON.stringify(values), path });
  return `api/assembly/${encodeURIComponent(name)}/download/${encodeURIComponent(key)}?${search}`;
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
  if (magic !== "CDM1") {
    throw new Error(`not a cadder mesh (${magic})`);
  }
  const [vertices = 0, triangles = 0, colors = 0] = new Uint32Array(buffer, 4, 3);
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
