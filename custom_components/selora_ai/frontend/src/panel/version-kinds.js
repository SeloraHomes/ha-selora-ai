// The kinds of subject with a version history: automations and scenes.
//
// The History drawer (`render-version-history.js`), the loader and the restore
// read everything that differs between the two from here — where the loaded
// versions are kept on the host, which command lists them, how a version is
// put back — so a scene's history is the automation's, not a copy of it.

export const AUTOMATION_HISTORY = {
  name: "automation",
  idField: "automation_id",
  versionsType: "selora_ai/get_automation_versions",
  versionsKey: "_versions",
  loadingKey: "_loadingVersions",
  // Through the YAML editor's path, which keeps the on/off switch as it is.
  restore: (host, id, version) =>
    host._restoreVersion(
      id,
      version.version_id,
      version.yaml || version.yaml_content || "",
    ),
};

export const SCENE_HISTORY = {
  name: "scene",
  idField: "scene_id",
  versionsType: "selora_ai/get_scene_versions",
  versionsKey: "_sceneVersions",
  loadingKey: "_loadingSceneVersions",
  restore: (host, id, version) => restoreSceneVersion(host, id, version),
};

/** Fetch one subject's history, newest first, into the kind's host map. */
export async function loadVersions(host, kind, id) {
  host[kind.loadingKey] = { ...(host[kind.loadingKey] || {}), [id]: true };
  try {
    const result = await host.hass.callWS({
      type: kind.versionsType,
      [kind.idField]: id,
    });
    const ordered = Array.isArray(result) ? [...result].reverse() : [];
    host[kind.versionsKey] = {
      ...(host[kind.versionsKey] || {}),
      [id]: ordered,
    };
  } catch (err) {
    console.error("Failed to load version history", err);
    host._showToast(
      host._t("version_history_load_failed", "Failed to load version history."),
      "error",
    );
  } finally {
    host[kind.loadingKey] = { ...(host[kind.loadingKey] || {}), [id]: false };
  }
  host.requestUpdate();
}

// The scene is changed in place from the version — its name, the states it
// sets, its icon — and the restore is a version of its own, so it can be
// undone the same way.
async function restoreSceneVersion(host, sceneId, version) {
  const key = `${sceneId}_${version.version_id}`;
  host._restoringVersion = { ...host._restoringVersion, [key]: true };
  try {
    await host.hass.callWS({
      type: "selora_ai/restore_scene_version",
      scene_id: sceneId,
      version_id: version.version_id,
    });
    await host._loadScenes();
    await loadVersions(host, SCENE_HISTORY, sceneId);
    host._showToast(
      host._t("automation_management_version_restored", "Version restored."),
      "success",
    );
  } catch (err) {
    console.error("Failed to restore scene version", err);
    host._showToast(
      `${host._t("version_history_restore_failed", "Could not restore this version:")} ${err.message}`,
      "error",
    );
  } finally {
    host._restoringVersion = { ...host._restoringVersion, [key]: false };
  }
  host.requestUpdate();
}

// After the scenes list is re-read, refetch every open scene history: an edit
// anywhere — chat, the scene card, Home Assistant's editor — ends in a list
// reload, so asking here covers them all. Always, not when the count moved:
// at the cap an edit evicts as many versions as it adds, and a version can be
// rewritten in place (Selora's message on an edit first seen outside, the
// summary written later).
export function refreshOpenSceneHistories(host) {
  for (const s of host._scenes || []) {
    const id = s.scene_id;
    if (id && host._sceneActiveTab?.[id] === "history") {
      loadVersions(host, SCENE_HISTORY, id);
    }
  }
}
