// A Health finding's technical details: what a developer needs (a file and
// line, an integration's domain) and most owners don't. The card keeps them
// collapsed under its text; the Ask prompts always carry them, since an AI
// can use them where a person can't.
import { html } from "lit";

export function technicalLines(rec) {
  return (rec.technical || [])
    .filter((row) => row && row.label && row.value)
    .map((row) => `${row.label}: ${row.value}`);
}

// A timestamp row arrives as ISO (the Ask prompts send it as is) and is
// shown as the viewer's local date and time.
export function formatTechnicalTime(host, iso) {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  return date.toLocaleString(
    host.hass?.locale?.language || host.hass?.language || undefined,
    {
      day: "numeric",
      month: "short",
      hour: "numeric",
      minute: "2-digit",
      second: "2-digit",
    },
  );
}

function technicalValue(host, row) {
  if (row.time) return formatTechnicalTime(host, row.value);
  return row.code ? html`<code>${row.value}</code>` : row.value;
}

export function renderTechnical(host, rec) {
  const rows = (rec.technical || []).filter(
    (row) => row && row.label && row.value,
  );
  if (!rows.length) return "";
  return html`
    <details class="audit-card-tech">
      <summary>
        ${host._t("insights_technical_details", "Technical details")}
      </summary>
      <dl>
        ${rows.map(
          (row) => html`
            <dt>${row.label}</dt>
            <dd>${technicalValue(host, row)}</dd>
          `,
        )}
      </dl>
    </details>
  `;
}
