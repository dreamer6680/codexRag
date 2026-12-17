const SUPPORTED = [".pdf", ".txt", ".md"];

/** A folder drop can be large; cap one batch so the UI stays responsive. */
export const MAX_BATCH_FILES = 100;

/** Directories that are never document sources and can be huge. */
const SKIPPED_DIRECTORIES = new Set(["node_modules"]);

export type UploadCandidate = { file: File; relativePath: string };

export type DirectoryReaderLike = {
  readEntries: (
    onSuccess: (entries: DirectoryEntryLike[]) => void,
    onError?: (error: unknown) => void,
  ) => void;
};

/** Minimal shape of the FileSystemEntry API used by drag and drop. */
export type DirectoryEntryLike = {
  isFile: boolean;
  isDirectory: boolean;
  name: string;
  fullPath?: string;
  file?: (onSuccess: (file: File) => void, onError?: (error: unknown) => void) => void;
  createReader?: () => DirectoryReaderLike;
};

/** The RAG API only accepts these; reject others before uploading. */
export function isSupportedUpload(name: string): boolean {
  const lower = name.toLowerCase();
  return SUPPORTED.some(extension => lower.endsWith(extension));
}

/** Split a plain file batch into uploadable and skipped names. */
export function splitUploads<T extends { name: string }>(files: T[]) {
  return {
    accepted: files.filter(file => isSupportedUpload(file.name)),
    skipped: files.filter(file => !isSupportedUpload(file.name)),
  };
}

/** Split dropped candidates by their real file name, not their folder path. */
export function filterUploadCandidates(candidates: UploadCandidate[]) {
  return {
    accepted: candidates.filter(candidate => isSupportedUpload(candidate.file.name)),
    skipped: candidates.filter(candidate => !isSupportedUpload(candidate.file.name)),
  };
}

/** Build candidates from a file input, keeping the folder path when present. */
export function candidatesFromFileList(files: FileList | File[]): UploadCandidate[] {
  return Array.from(files).map(file => ({
    file,
    relativePath: cleanPath(file.webkitRelativePath, file.name),
  }));
}

/**
 * Normalise a browser-provided path.
 *
 * `fullPath` arrives as `/folder/sub/file.md`; traversal segments are dropped so
 * the value can safely become a display name.
 */
export function cleanPath(path: string | undefined, fallback: string): string {
  const parts = (path || "")
    .replace(/\\/g, "/")
    .split("/")
    .filter(part => part && part !== "." && part !== "..");
  return parts.join("/") || fallback;
}

/** Read every entry from a directory reader; browsers page at ~100 items. */
async function readAllEntries(reader: DirectoryReaderLike): Promise<DirectoryEntryLike[]> {
  const entries: DirectoryEntryLike[] = [];
  for (;;) {
    const batch = await new Promise<DirectoryEntryLike[]>(resolve => {
      try {
        reader.readEntries(resolve, () => resolve([]));
      } catch {
        resolve([]);
      }
    });
    if (!batch.length) return entries;
    entries.push(...batch);
  }
}

/** Recursively expand dropped files and folders into upload candidates. */
export async function collectEntries(entries: DirectoryEntryLike[]): Promise<UploadCandidate[]> {
  const collected: UploadCandidate[] = [];
  for (const entry of entries) {
    if (entry.isFile && entry.file) {
      const file = await new Promise<File | null>(resolve => {
        try {
          entry.file!(resolve, () => resolve(null));
        } catch {
          resolve(null);
        }
      });
      if (file) collected.push({ file, relativePath: cleanPath(entry.fullPath, file.name) });
      continue;
    }
    if (!entry.isDirectory || !entry.createReader) continue;
    if (entry.name.startsWith(".") || SKIPPED_DIRECTORIES.has(entry.name)) continue;

    const reader = entry.createReader();
    const children = await readAllEntries(reader);
    collected.push(...await collectEntries(children));
  }
  return collected;
}

/** Expand a drop payload, falling back to a flat file list where entries are unavailable. */
export async function candidatesFromDataTransfer(dataTransfer: DataTransfer): Promise<UploadCandidate[]> {
  const entries = Array.from(dataTransfer.items || [])
    .filter(item => item.kind === "file")
    .map(item => {
      const getEntry = (item as unknown as { webkitGetAsEntry?: () => DirectoryEntryLike | null }).webkitGetAsEntry;
      return getEntry ? getEntry.call(item) : null;
    })
    .filter((entry): entry is DirectoryEntryLike => Boolean(entry));

  if (entries.length) return collectEntries(entries);
  return candidatesFromFileList(dataTransfer.files || []);
}
