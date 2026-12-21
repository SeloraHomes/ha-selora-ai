import { css } from "lit";

// The phone-approval dialog's account of a request (render-mcp-approvals.js):
// what it does and on what, with the exact call folded under details. The
// dialog itself is the file-access one.
export const mcpApprovalStyles = css`
  .mcp-approval-asked {
    margin-top: 8px;
    padding: 12px 14px;
    border-left: 3px solid var(--divider-color, rgba(127, 127, 127, 0.3));
  }
  .mcp-approval-what {
    font-size: 16px;
    font-weight: 600;
    overflow-wrap: anywhere;
  }
  .mcp-approval-targets {
    list-style: none;
    margin: 8px 0 0;
    padding: 0;
    display: flex;
    flex-direction: column;
    gap: 6px;
  }
  .mcp-approval-targets li {
    display: flex;
    align-items: center;
    gap: 8px;
    font-size: 14px;
    min-width: 0;
  }
  .mcp-approval-targets ha-icon {
    --mdc-icon-size: 20px;
    flex: none;
    color: var(--secondary-text-color);
  }
  .mcp-approval-target-name {
    overflow-wrap: anywhere;
  }
  .mcp-approval-target-detail,
  .mcp-approval-more {
    font-size: 13px;
    color: var(--secondary-text-color);
  }
  .mcp-approval-target-detail::before {
    content: "· ";
  }
  .mcp-approval-more {
    margin-top: 6px;
  }
  .mcp-approval-details {
    margin-top: 10px;
    font-size: 13px;
    color: var(--secondary-text-color);
  }
  .mcp-approval-details summary {
    cursor: pointer;
  }
  .mcp-approval-details code {
    display: block;
    margin-top: 6px;
    white-space: pre-wrap;
    overflow-wrap: anywhere;
    font-size: 12px;
  }
`;
