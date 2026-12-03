const { readFileSync, writeFileSync } = require("fs");
const {
  computeBuildId,
  walkJs,
  BUILD_PLACEHOLDER,
  SELF_KEY,
} = require("./build-id.js");
const { exec } = require("child_process");
const esbuild = require("esbuild");
const { patchBuiltBundle } = require("./postbuild.js");

// One status line instead of prettier's line per file. Commands run async with
// their output captured, so the spinner can animate; the output is printed only
// when a command fails. Without a TTY (CI, pipes) the frames are skipped.
const FRAMES = ["⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏"];
const spinner = {
  timer: null,
  text: "",
  start(text) {
    this.text = text;
    if (!process.stderr.isTTY || this.timer) return;
    let i = 0;
    this.timer = setInterval(() => {
      process.stderr.write(
        `\r\x1b[2K${FRAMES[i++ % FRAMES.length]} ${this.text}`,
      );
    }, 80);
  },
  stop() {
    if (!this.timer) return;
    clearInterval(this.timer);
    this.timer = null;
    process.stderr.write("\r\x1b[2K");
  },
};

function fail(output) {
  spinner.stop();
  if (output)
    process.stderr.write(output.endsWith("\n") ? output : output + "\n");
  process.exit(1);
}

function run(cmd) {
  return new Promise((resolve) => {
    exec(cmd, { maxBuffer: 64 * 1024 * 1024 }, (err, stdout, stderr) => {
      if (err) fail(`$ ${cmd}\n${stdout}${stderr}`);
      resolve();
    });
  });
}

const manifest = JSON.parse(readFileSync("../manifest.json", "utf-8"));
const version = JSON.stringify(manifest.version);

const define = { __SELORA_VERSION__: version };

// Build identity for the code-skew handshake: the panel reports it to
// `selora_ai/version_status`, which compares it with `panel.build.json` on
// disk. A browser running a bundle built from other sources than the deployed
// ones is told to reload. Derived from the built bundle's bytes (not a
// timestamp) so rebuilding unchanged sources produces no diff — the committed
// bundle only moves when the artifact does. Written after the sources are
// formatted below.

// ─ Pre-build guard: backticks inside lit tagged-template literals ──
// Lit's html`...` opens with a backtick and ANY raw backtick inside the
// template — including in CSS or HTML comments — closes the template
// early. esbuild bundles the broken result without complaining, so the
// failure surfaces in the browser as "x(...) is not a function" pointing
// at a CSS comment line.
//
// We scan every source file for ``html`...` `` blocks and reject any
// stray backticks inside them. Two safe escape hatches: ``\``` (the
// JS-level escape) or the placeholder hole ``${"`"}`` for a literal
// backtick at runtime. The guard runs before bundling so the failure
// shows up locally, never in production.
function scanForUnescapedBackticksInHtmlTemplates(path) {
  const src = readFileSync(path, "utf8");
  const issues = [];
  // Match html`...` and css`...` (greedy backtick close). We catch
  // both because CSS template literals have the same termination
  // problem — a stray backtick inside a /* */ block comment closes
  // the template early. We only catch top-level templates here;
  // nested template literals get their own scan since the inner
  // template's backticks are themselves balanced. Good enough —
  // most regressions are unbalanced top-level templates.
  const re = /\b(?:html|css)\s*`/g;
  let m;
  while ((m = re.exec(src)) !== null) {
    const start = m.index + m[0].length;
    // Walk to the matching close, tracking ${...} expression nesting
    // so backticks inside Lit expression interpolations don't trip us.
    let i = start;
    let depth = 0;
    while (i < src.length) {
      const ch = src[i];
      if (ch === "\\") {
        i += 2;
        continue;
      }
      if (ch === "$" && src[i + 1] === "{") {
        depth++;
        i += 2;
        continue;
      }
      if (ch === "}" && depth > 0) {
        depth--;
        i++;
        continue;
      }
      if (ch === "`" && depth === 0) {
        // Found the matching close.
        break;
      }
      i++;
    }
    // Build the static-text-only view of this template by stripping
    // the bytes inside ${...} expression holes (where backticks are
    // legal JS template-literal delimiters, not template-closers).
    // The remaining bytes are the static template text — that's
    // where stray backticks would break the template open early.
    let staticText = "";
    let staticOffsets = []; // map staticText pos -> source pos
    {
      let j = start;
      let d = 0;
      while (j < i) {
        const ch = src[j];
        if (ch === "\\") {
          if (d === 0) {
            staticText += src.slice(j, j + 2);
            staticOffsets.push(j, j + 1);
          }
          j += 2;
          continue;
        }
        if (ch === "$" && src[j + 1] === "{") {
          d++;
          j += 2;
          continue;
        }
        if (ch === "}" && d > 0) {
          d--;
          j++;
          continue;
        }
        if (d === 0) {
          staticText += ch;
          staticOffsets.push(j);
        }
        j++;
      }
    }
    // Pull out CSS/HTML comments from the static text only; flag any
    // that contain a backtick. The JS-comment form ``//`` doesn't
    // appear in template text in this codebase, so we only scan the
    // block-comment shapes the user actually writes.
    const commentRe = /\/\*[\s\S]*?\*\/|<!--[\s\S]*?-->/g;
    let cm;
    while ((cm = commentRe.exec(staticText)) !== null) {
      if (cm[0].includes("`")) {
        const offset = staticOffsets[cm.index] ?? start;
        const lineNum = src.slice(0, offset).split("\n").length;
        issues.push({ path, line: lineNum, snippet: cm[0].slice(0, 80) });
      }
    }
  }
  return issues;
}

// Catches the most common shape that slips past the template-aware
// guard: ``code-style emphasis`` inside a /* */ block comment. Once
// one of these lands inside an html`/css` template, the walker can't
// even reach the back end of the template, so it never inspects the
// bad comment. We only flag block comments (// JS line-comments are
// safe because they terminate at newline before the template parser
// sees them).
function scanForDoubleBacktickInBlockComments(path) {
  const src = readFileSync(path, "utf8");
  const issues = [];
  const re = /\/\*[\s\S]*?\*\//g;
  let m;
  while ((m = re.exec(src)) !== null) {
    if (m[0].includes("``")) {
      const lineNum = src.slice(0, m.index).split("\n").length;
      issues.push({ path, line: lineNum, snippet: m[0].slice(0, 80) });
    }
  }
  return issues;
}

function preBuildGuard() {
  const issues = [];
  for (const file of walkJs("src")) {
    issues.push(...scanForUnescapedBackticksInHtmlTemplates(file));
    issues.push(...scanForDoubleBacktickInBlockComments(file));
  }
  if (issues.length === 0) return;
  spinner.stop();
  console.error(
    "\nBuild aborted: backtick(s) found inside html`...` template " +
      "comments. These close the lit template early and produce a " +
      "broken bundle that crashes in the browser as " +
      '"x(...) is not a function". Remove the backticks (or escape ' +
      "with \\` if literal text is required):\n",
  );
  for (const i of issues) {
    console.error(`  ${i.path}:${i.line}  ${i.snippet}`);
  }
  process.exit(1);
}

/** Bundle, patch and format `panel.js` with `buildId` baked in. */
async function emitBundle(buildId) {
  try {
    await esbuild.build({
      entryPoints: ["src/panel.js"],
      bundle: true,
      format: "esm",
      outfile: "panel.js",
      logLevel: "silent",
      define: { ...define, [SELF_KEY]: JSON.stringify(buildId) },
    });
  } catch (err) {
    const msgs = await esbuild.formatMessages(err.errors ?? [], {
      kind: "error",
      color: process.stderr.isTTY,
    });
    fail(msgs.join("") || String(err));
  }
  patchBuiltBundle();

  // Format built output
  await run("npx prettier --write --log-level warn panel.js");
}

/** Bundle the dashboard helper Home Assistant loads on every page
 * (`dashboard_display.py`). Kept apart from the panel: it must stay small,
 * and it ships no lit. */
async function emitDashboardHelper() {
  try {
    await esbuild.build({
      entryPoints: ["src/dashboards/selora-dashboards.js"],
      bundle: true,
      format: "esm",
      minify: true,
      outfile: "selora-dashboards.js",
      logLevel: "silent",
    });
  } catch (err) {
    const msgs = await esbuild.formatMessages(err.errors ?? [], {
      kind: "error",
      color: process.stderr.isTTY,
    });
    fail(msgs.join("") || String(err));
  }
}

async function build() {
  const started = Date.now();
  spinner.start("Formatting sources");
  await run(
    "npx prettier --write --log-level warn 'src/**/*.js' build.js postbuild.js",
  );

  spinner.text = "Checking templates";
  preBuildGuard();

  spinner.text = "Bundling panel.js";
  // The id identifies the built bundle, which it also lives inside — so build
  // once with a placeholder standing in for it, hash *that* artifact, then
  // build again for real. See build-id.js for why the id tracks the output
  // rather than the inputs. The extra pass costs about half a second.
  await emitBundle(BUILD_PLACEHOLDER);
  const buildId = computeBuildId(readFileSync("panel.js"));

  await emitBundle(buildId);

  spinner.text = "Bundling selora-dashboards.js";
  await emitDashboardHelper();

  // Sidecar the backend reads to answer "is this browser's bundle current?".
  // Ships with the component, so a deploy always carries it alongside panel.js.
  writeFileSync(
    "panel.build.json",
    JSON.stringify({ build: buildId }, null, 2) + "\n",
    "utf8",
  );

  spinner.stop();
  const secs = ((Date.now() - started) / 1000).toFixed(1);
  console.log(`✓ panel.js built in ${secs}s (build ${buildId})`);
}

build();
