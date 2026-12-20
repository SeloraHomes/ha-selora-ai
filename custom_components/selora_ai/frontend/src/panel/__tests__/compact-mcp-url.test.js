import { describe, it, expect } from "vitest";

import { compactMcpUrl } from "../render-settings.js";

describe("the compact MCP address", () => {
  it("adds the parameter to a plain address", () => {
    expect(compactMcpUrl("https://hub/api/selora_ai/mcp")).toBe(
      "https://hub/api/selora_ai/mcp?tools=compact",
    );
  });

  it("keeps a query the address already has", () => {
    expect(compactMcpUrl("https://x.example/mcp?k=1")).toBe(
      "https://x.example/mcp?k=1&tools=compact",
    );
  });
});
