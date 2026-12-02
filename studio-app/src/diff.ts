// The design diff's data (cadder.diff.report.report_data) and where it comes from: the studio
// server (a diff run in the background) or the single-file report (embedded in the page).

import { ApiError } from "./api";

export type PartStatus = "changed" | "added" | "removed" | "unchanged" | "error";
export type InstanceStatus = "modified" | "moved" | "added" | "removed" | "unchanged";

/** Ids into DiffData.meshes; null: no mesh. */
export interface Meshes {
  meshA: string | null; // before
  meshB: string | null; // after
  meshAdded: string | null; // material only in after
  meshRemoved: string | null; // material only in before
  addedVolume: number | null;
  removedVolume: number | null;
}

export interface PartStats {
  triangles: number;
  volume: number;
  bbox_min: number[];
  bbox_max: number[];
  centroid: number[];
  hash: string;
}

export interface PartDiff extends Meshes {
  name: string;
  status: PartStatus;
  note: string;
  before: PartStats | null;
  after: PartStats | null;
  volume_delta: number | null;
  size_delta: number[] | null;
  shift: number[] | null;
}

export interface InstanceDiff extends Meshes {
  label: string;
  path?: string | null; // the node path, when both revisions have assembly models
  printed: boolean;
  status: InstanceStatus;
  shift: number[] | null;
  rotated: boolean;
  volume: number;
}

export interface AssemblyDiff {
  name: string;
  status: "changed" | "added" | "removed" | "unchanged" | "error";
  note: string;
  counts: Record<string, number>;
  instances: InstanceDiff[];
}

export interface Revision {
  label: string;
  commit: string;
}

export interface SourceChanges {
  log: string[];
  files: { path: string; added: number; deleted: number }[];
  params: string;
  parts: Record<string, { path?: string; diff?: string; fem?: string }>;
}

export interface DiffData {
  a: Revision;
  b: Revision;
  parts: PartDiff[];
  assemblies: AssemblyDiff[];
  meshes: Record<string, string>; // deflated base64 float32 triangles (9 per triangle)
  source: SourceChanges;
}

export interface DiffStatus {
  state: "none" | "running" | "done" | "error";
  a?: string;
  b?: string;
  step?: string;
  error?: string | null;
}

/** A revision's short name: its label, with the commit when that says more. */
export function revisionName(r: Revision): string {
  return r.commit === r.label || r.commit === "WORKTREE" ? r.label : `${r.label} (${r.commit.slice(0, 8)})`;
}

/** Decode a mesh of DiffData.meshes into triangle vertices. */
export async function decodeTriangles(data: string): Promise<Float32Array> {
  const binary = atob(data);
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i++) bytes[i] = binary.charCodeAt(i);
  const stream = new Blob([bytes]).stream().pipeThrough(new DecompressionStream("deflate"));
  return new Float32Array(await new Response(stream).arrayBuffer());
}

async function json<T>(url: string, init?: RequestInit): Promise<T> {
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
  return response.json() as Promise<T>;
}

/** The Changes tab's state: the revisions, the diff job and its result. Fires "change". */
export class DiffStore extends EventTarget {
  revisions: { name: string; label: string }[] = [];
  a = "HEAD";
  b = "WORKTREE";
  status: DiffStatus = { state: "none" };
  data: DiffData | null = null;
  error = "";
  readonly embedded: boolean;
  private polling = false;

  /** ``embedded``: the report's data (no server). */
  constructor(embedded: DiffData | null = null) {
    super();
    this.embedded = embedded !== null;
    this.data = embedded;
  }

  private changed(): void {
    this.dispatchEvent(new Event("change"));
  }

  /** Ask the server for the revisions and any diff already run (once, when the tab opens). */
  async start(): Promise<void> {
    if (this.embedded || this.revisions.length) return;
    try {
      this.revisions = (await json<{ revisions: { name: string; label: string }[] }>("api/revisions")).revisions;
      this.status = await json<DiffStatus>("api/diff");
      if (this.status.state !== "none") {
        this.a = this.status.a ?? this.a;
        this.b = this.status.b ?? this.b;
      }
      this.changed();
      await this.follow();
    } catch (error) {
      this.error = String((error as Error).message ?? error);
      this.changed();
    }
  }

  async compare(): Promise<void> {
    this.error = "";
    try {
      this.status = await json<DiffStatus>(
        `api/diff?a=${encodeURIComponent(this.a)}&b=${encodeURIComponent(this.b)}`,
        { method: "POST" },
      );
      this.changed();
      await this.follow();
    } catch (error) {
      this.error = String((error as Error).message ?? error);
      this.changed();
    }
  }

  /** Poll a running diff until it ends, then fetch its data. */
  private async follow(): Promise<void> {
    if (this.polling) return;
    this.polling = true;
    try {
      while (this.status.state === "running") {
        await new Promise((resolve) => setTimeout(resolve, 700));
        this.status = await json<DiffStatus>("api/diff");
        this.changed();
      }
      if (this.status.state === "done") {
        this.data = await json<DiffData>("api/diff/data");
        this.changed();
      }
    } finally {
      this.polling = false;
    }
  }

  /** The changes by part name and assembly name, for badges elsewhere. */
  partStatus(name: string): PartStatus | null {
    const found = this.data?.parts.find((p) => p.name === name);
    return found && found.status !== "unchanged" ? found.status : null;
  }

  assemblyStatus(name: string): AssemblyDiff["status"] | null {
    const found = this.data?.assemblies.find((a) => a.name === name);
    return found && found.status !== "unchanged" ? found.status : null;
  }

  /** The changed instances of an assembly by node path. */
  instanceStatus(assembly: string): Map<string, InstanceStatus> {
    const found = this.data?.assemblies.find((a) => a.name === assembly);
    const statuses = new Map<string, InstanceStatus>();
    for (const instance of found?.instances ?? []) {
      if (instance.path && instance.status !== "unchanged") statuses.set(instance.path, instance.status);
    }
    return statuses;
  }
}
