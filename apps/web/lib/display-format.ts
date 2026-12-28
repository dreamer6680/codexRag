export interface TenantDisplay {
  primary: string;
  secondary: string;
  initials: string;
  isPersonal: boolean;
  fullLabel: string;
}

export interface UserDisplay {
  primary: string;
  secondary: string;
  initials: string;
  fullLabel: string;
}

export interface PathDisplay {
  fileName: string;
  directory: string;
  displayPath: string;
}

export interface FrontmatterResult {
  metadata: Record<string, string | string[]>;
  body: string;
  hasFrontmatter: boolean;
}

const CJK_CHAR_RE = /[\u4e00-\u9fff\u3400-\u4dbf]/;
const MEANINGFUL_CHAR_RE = /[\u4e00-\u9fff\u3400-\u4dbfA-Za-z0-9]/;

function extractInitials(raw: string): string {
  const trimmed = raw.trim();
  if (!trimmed) return "?";

  const firstMeaningfulIdx = trimmed.search(MEANINGFUL_CHAR_RE);
  if (firstMeaningfulIdx === -1) {
    return trimmed.slice(0, 1).toUpperCase();
  }

  const meaningful = trimmed.slice(firstMeaningfulIdx);
  const firstChar = meaningful[0];
  if (CJK_CHAR_RE.test(firstChar)) {
    return firstChar;
  }

  const words = meaningful
    .split(/[\s._\-/@]+/)
    .map((part) => part.replace(/^[^A-Za-z0-9]+/, ""))
    .filter((part) => part.length > 0);

  if (words.length >= 2) {
    return `${words[0][0]}${words[1][0]}`.toUpperCase();
  }

  const alphaNum = meaningful.replace(/[^A-Za-z0-9]/g, "");
  if (alphaNum.length >= 2) {
    return alphaNum.slice(0, 2).toUpperCase();
  }
  return (alphaNum || firstChar).toUpperCase();
}

export function formatTenantDisplay(tenant: {
  name: string;
  slug?: string;
  role?: string;
}): TenantDisplay {
  const trimmedName = tenant.name.trim();
  const slug = tenant.slug?.trim() ?? "";

  if (slug.startsWith("personal-") && trimmedName.includes("@")) {
    return {
      primary: "个人空间",
      secondary: trimmedName,
      initials: "个",
      isPersonal: true,
      fullLabel: `个人空间 (${trimmedName})`,
    };
  }

  const primary = trimmedName || "未命名空间";
  return {
    primary,
    secondary: slug,
    initials: extractInitials(primary),
    isPersonal: false,
    fullLabel: trimmedName,
  };
}

export function formatUserDisplay(user: {
  displayName?: string | null;
  email?: string | null;
}): UserDisplay {
  const rawName = user.displayName?.trim() ?? "";
  const rawEmail = user.email?.trim() ?? "";

  if (rawName) {
    const secondary = rawEmail && rawEmail !== rawName ? rawEmail : "";
    return {
      primary: rawName,
      secondary,
      initials: extractInitials(rawName),
      fullLabel: secondary ? `${rawName} (${secondary})` : rawName,
    };
  }

  if (rawEmail) {
    const atIndex = rawEmail.indexOf("@");
    const localPart = atIndex > 0 ? rawEmail.slice(0, atIndex) : rawEmail;
    return {
      primary: localPart,
      secondary: rawEmail,
      initials: extractInitials(localPart),
      fullLabel: rawEmail,
    };
  }

  return {
    primary: "未知用户",
    secondary: "",
    initials: "未",
    fullLabel: "未知用户",
  };
}

export function formatPathEllipsis(path: string, maxLen = 40): PathDisplay {
  const normalized = path.trim().replace(/\\/g, "/").replace(/\/+$/, "");
  if (!normalized) {
    return { fileName: "", directory: "", displayPath: "" };
  }

  const segments = normalized.split("/").filter(Boolean);
  if (segments.length <= 1) {
    const fileName = segments[0] ?? normalized;
    return { fileName, directory: "", displayPath: fileName };
  }

  const fileName = segments[segments.length - 1];
  const dirSegments = segments.slice(0, -1);
  const directory = dirSegments.join("/");
  const fullPath = `${directory}/${fileName}`;

  if (fullPath.length <= maxLen) {
    return { fileName, directory, displayPath: fullPath };
  }

  if (dirSegments.length >= 3) {
    const first = dirSegments[0];
    const last = dirSegments[dirSegments.length - 1];
    const collapsed = `${first}/…/${last}/${fileName}`;
    return { fileName, directory, displayPath: collapsed };
  }

  if (dirSegments.length === 2) {
    return {
      fileName,
      directory,
      displayPath: `${dirSegments[0]}/…/${fileName}`,
    };
  }

  return {
    fileName,
    directory,
    displayPath: `…/${fileName}`,
  };
}

function unquoteYamlScalar(value: string): string {
  const trimmed = value.trim();
  if (
    (trimmed.startsWith('"') && trimmed.endsWith('"') && trimmed.length >= 2) ||
    (trimmed.startsWith("'") && trimmed.endsWith("'") && trimmed.length >= 2)
  ) {
    return trimmed.slice(1, -1);
  }
  return trimmed;
}

const FRONTMATTER_KEY_RE = /^([A-Za-z0-9_\-\u4e00-\u9fff.]+)\s*:\s*(.*)$/;
const FRONTMATTER_LIST_ITEM_RE = /^\s*-\s+(.*)$/;

export function extractFrontmatter(markdown: string): FrontmatterResult {
  const untouched: FrontmatterResult = {
    metadata: {},
    body: markdown,
    hasFrontmatter: false,
  };

  if (!markdown) return untouched;

  const openingMatch = markdown.match(/^---[ \t]*\r?\n/);
  if (!openingMatch) return untouched;

  const afterOpening = markdown.slice(openingMatch[0].length);
  const lines = afterOpening.split(/\r?\n/);

  let closingLineIdx = -1;
  for (let i = 0; i < lines.length; i += 1) {
    if (/^---[ \t]*$/.test(lines[i])) {
      closingLineIdx = i;
      break;
    }
  }

  if (closingLineIdx === -1) {
    return untouched;
  }

  const headerLines = lines.slice(0, closingLineIdx);
  const metadata: Record<string, string | string[]> = {};
  let currentListKey: string | null = null;

  for (const line of headerLines) {
    const trimmed = line.trim();
    if (!trimmed || trimmed.startsWith("#")) {
      continue;
    }

    const listMatch = line.match(FRONTMATTER_LIST_ITEM_RE);
    if (listMatch) {
      if (!currentListKey) {
        return untouched;
      }
      const existing = metadata[currentListKey];
      const item = unquoteYamlScalar(listMatch[1]);
      if (Array.isArray(existing)) {
        existing.push(item);
      } else {
        metadata[currentListKey] = [item];
      }
      continue;
    }

    const keyMatch = line.match(FRONTMATTER_KEY_RE);
    if (!keyMatch) {
      return untouched;
    }

    const key = keyMatch[1].trim();
    const rawVal = keyMatch[2].trim();

    if (rawVal === "") {
      metadata[key] = [];
      currentListKey = key;
    } else if (rawVal.startsWith("[") && rawVal.endsWith("]")) {
      const inner = rawVal.slice(1, -1).trim();
      metadata[key] = inner
        ? inner
            .split(",")
            .map((part) => unquoteYamlScalar(part))
            .filter((part) => part.length > 0)
        : [];
      currentListKey = null;
    } else {
      metadata[key] = unquoteYamlScalar(rawVal);
      currentListKey = null;
    }
  }

  if (Object.keys(metadata).length === 0) {
    return untouched;
  }

  const bodyLines = lines.slice(closingLineIdx + 1);
  let bodyStart = 0;
  while (bodyStart < bodyLines.length && bodyLines[bodyStart].trim() === "") {
    bodyStart += 1;
  }
  const lineEnding = markdown.includes("\r\n") ? "\r\n" : "\n";
  const body = bodyLines.slice(bodyStart).join(lineEnding);

  return {
    metadata,
    body,
    hasFrontmatter: true,
  };
}
