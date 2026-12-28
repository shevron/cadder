// The PNG of the 3D view: its item in the Download menu, and its settings. The server draws it
// (cadder.studio.picture) from what the view shows.

import { html, type TemplateResult } from "lit";
import { assemblyPictureUrl, partPictureUrl } from "./api";
import { DEFAULT_PICTURE, type PictureSettings, type Store } from "./store";
import { checkbox, type DownloadItem, segmented } from "./ui";
import { type Viewer } from "./viewer";

/** The Download menu's PNG: of everything in view, whatever is selected. */
export function pictureItem(store: Store, viewer: Viewer): DownloadItem | null {
  const view = store.view;
  if (view.type === "none") {
    return null;
  }
  const url = view.type === "part" ? partPictureUrl(view.id) : assemblyPictureUrl(view.name, store.values);
  return { label: "PNG", hint: "Picture of the 3D view", url, body: () => pictureRequest(store, viewer) };
}

function pictureRequest(store: Store, viewer: Viewer): object {
  const { scale, crop, transparent } = store.settings.picture;
  return { ...viewer.look(), options: { scale: scale * window.devicePixelRatio, crop, transparent } };
}

/** Whether the pictures' settings are the defaults. */
export function defaultPicture({ scale, crop, transparent }: PictureSettings): boolean {
  return (
    scale === DEFAULT_PICTURE.scale && crop === DEFAULT_PICTURE.crop && transparent === DEFAULT_PICTURE.transparent
  );
}

/** The settings of the pictures, under their group's title. */
export function renderPictureSettings(store: Store): TemplateResult {
  const picture = store.settings.picture;
  const set = (changes: Partial<PictureSettings>): void =>
    store.updateSettings({ picture: { ...picture, ...changes } });
  return html`
    ${segmented(
      [
        { value: "1", label: "1×" },
        { value: "2", label: "2×" },
        { value: "4", label: "4×" },
      ],
      String(picture.scale),
      (value) => set({ scale: Number(value) }),
      { radio: true, label: "Resolution of pictures" },
    )}
    <p class="muted hint">Resolution, relative to the screen. Pictures are at most 32 megapixels before cropping.</p>
    <div class="checks">
      ${checkbox("Crop to the model", picture.crop, (crop) => set({ crop }))}
      ${checkbox("Transparent background", picture.transparent, (transparent) => set({ transparent }))}
    </div>
  `;
}
