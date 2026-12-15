// Which recipe wizard step comes next or before, and which are numbered.
// Internal steps: 1 Overview, 2 Settings, 3 Match, 4 Set up, 5 Activate.
// A step with nothing to do is skipped, unless it is blocked: then the
// wizard lands on it so it can show why.

export function nextWizardStep(current, { settings, match }) {
  let next = current + 1;
  if (next === 2 && !settings.has && settings.ok) next = 3;
  if (next === 3 && !match.has && match.ok) next = 4;
  return next;
}

export function prevWizardStep(current, { settings, match }) {
  let prev = current - 1;
  if (prev === 3 && !match.has) prev = 2;
  if (prev === 2 && !settings.has) prev = 1;
  return prev;
}

// The numbered steps shown in the rail; Settings drops out when the
// recipe has nothing to set, unless the wizard is on it.
export function visibleWizardSteps(current, hasSettings) {
  return [2, 3, 4, 5].filter((s) => s !== 2 || hasSettings || current === 2);
}
