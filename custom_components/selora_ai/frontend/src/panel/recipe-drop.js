// A recipe archive dropped anywhere it makes sense: the chat composer, the
// chat pane, or the Recipes and Dashboards pages. Every path posts to the
// same upload endpoint as the install card, which does all the checking
// that matters (admin only, size caps, format by magic bytes, safe
// extraction, manifest validation); the suffix test here only decides
// whether a dropped file is meant as a recipe at all.

export const RECIPE_ARCHIVE_SUFFIXES = [".tar.gz", ".tgz", ".zip"];

// What browsers report for those suffixes while a drag is in flight, when
// they report anything: file names are hidden until the drop.
const ARCHIVE_MIME = new Set([
  "application/gzip",
  "application/x-gzip",
  "application/x-tar",
  "application/x-gtar",
  "application/x-compressed-tar",
  "application/x-tgz",
  "application/zip",
  "application/x-zip",
  "application/x-zip-compressed",
]);

export function isRecipeArchiveName(name) {
  const lower = (name || "").toLowerCase();
  return RECIPE_ARCHIVE_SUFFIXES.some((s) => lower.endsWith(s));
}

export function unsupportedArchiveMessage(host, name) {
  return `${host._t("recipes_install_unsupported_file_prefix", "Unsupported file:")} ${name}. ${host._t("recipes_install_unsupported_file_suffix", "Use a .tar.gz, .tgz, or .zip archive.")}`;
}

// What a file drag carries, judged from MIME types alone: "image",
// "archive", or "other". A file with no type counts as a possible
// archive, since some browsers give .tar.gz none; the drop checks the
// name before anything is sent.
export function dragKind(dataTransfer) {
  const items = Array.from(dataTransfer?.items || []).filter(
    (i) => i.kind === "file",
  );
  if (!items.length) return "other";
  if (items.some((i) => (i.type || "").startsWith("image/"))) return "image";
  if (items.some((i) => !i.type || ARCHIVE_MIME.has(i.type))) return "archive";
  return "other";
}

// The first recipe archive among dropped files, or null.
export function recipeArchiveIn(files) {
  return (
    Array.from(files || []).find((f) => isRecipeArchiveName(f.name)) || null
  );
}

// Upload a dropped archive and continue where the install card does: a
// newer or same version of an installed recipe is applied at once, any
// other opens its wizard, on its own page. From the chat, progress and
// errors show under the composer, since the Recipes page is not on screen.
export async function installDroppedRecipe(host, file) {
  const onChat = host._activeTab === "chat";
  const say = (message) => {
    if (onChat) host._attachmentNotice = message;
    else host._recipesInstallError = message;
  };
  if (!file) return;
  if (!isRecipeArchiveName(file.name)) {
    say(unsupportedArchiveMessage(host, file.name));
    return;
  }
  if (host._recipesUploadBusy || host._recipesUrlBusy || host._recipesBusy) {
    say(
      host._t(
        "recipes_drop_busy",
        "A recipe is already being installed. Try again in a moment.",
      ),
    );
    return;
  }
  if (onChat) {
    say(host._t("recipes_drop_uploading", "Uploading the recipe…"));
  }
  await host._uploadRecipeArchive(file);
  if (!onChat) return;
  if (host._activeTab === "chat") {
    // The upload failed before any page opened: keep the reason by the
    // composer, and off the Recipes page it was not dropped on.
    host._attachmentNotice = host._recipesInstallError || "";
    host._recipesInstallError = null;
  } else {
    host._attachmentNotice = "";
  }
}
