import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import {
  json,
  makeDetail,
  makeDocument,
  makeExtraction,
  mockApi,
  page,
  renderAt,
  reviewerMe,
  signedInAs,
  tokens,
  viewerMe,
} from "./utils";

const documentRoutes = (extraction = makeExtraction()) => ({
  "GET /api/v1/documents/doc-1": makeDetail(),
  "GET /api/v1/documents/doc-1/extraction": extraction,
  "GET /api/v1/documents/doc-1/deliveries": [],
  "GET /api/v1/documents/doc-1/corrections": [],
  "GET /api/v1/documents/doc-1/pages/1/image": () =>
    new Response(new Uint8Array([0x89, 0x50, 0x4e, 0x47]), { status: 200, headers: { "Content-Type": "image/png" } }),
});

describe("sign-in", () => {
  it("signs in and shows the documents", async () => {
    const calls = mockApi({
      "POST /api/v1/auth/login": tokens,
      "GET /api/v1/me": reviewerMe,
      "GET /api/v1/documents": page([makeDocument()]),
    });
    renderAt("/login");
    await userEvent.type(screen.getByLabelText("Email"), "rita@ledgerline.example");
    await userEvent.type(screen.getByLabelText("Password"), "correct horse battery");
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
    expect(await screen.findByRole("heading", { name: "Documents" })).toBeInTheDocument();
    expect(await screen.findByRole("link", { name: "DOC-1001" })).toBeInTheDocument();
    const login = calls.find((c) => c.key === "POST /api/v1/auth/login");
    expect(JSON.parse(String(login?.init?.body))).toEqual({ email: "rita@ledgerline.example", password: "correct horse battery" });
    expect(sessionStorage.getItem("extract.refresh")).toBe(tokens.refresh_token);
  });

  it("shows the server's message for wrong credentials", async () => {
    mockApi({
      "POST /api/v1/auth/login": () =>
        json({ error: { code: "unauthorized", message: "Invalid email or password" } }, 401),
    });
    renderAt("/login");
    await userEvent.type(screen.getByLabelText("Email"), "rita@ledgerline.example");
    await userEvent.type(screen.getByLabelText("Password"), "wrong-password");
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Invalid email or password");
  });
});

describe("documents", () => {
  it("uploads files and reports duplicates", async () => {
    let listed = 0;
    const calls = mockApi({
      ...signedInAs(reviewerMe),
      "GET /api/v1/documents": () => {
        listed += 1;
        return json(page([makeDocument({ status: "auto_accepted" })]));
      },
      "POST /api/v1/documents": () => json({ duplicate: true, document: makeDocument() }),
    });
    renderAt("/");
    expect(await screen.findByText("Auto accepted")).toBeInTheDocument();
    const file = new File(["%PDF-1.4"], "invoice.pdf", { type: "application/pdf" });
    await userEvent.upload(screen.getByLabelText("Upload documents"), file);
    expect(await screen.findByText(/already uploaded as DOC-1001/)).toBeInTheDocument();
    const post = calls.find((c) => c.key === "POST /api/v1/documents");
    expect(post?.init?.body).toBeInstanceOf(FormData);
    await waitFor(() => expect(listed).toBeGreaterThan(1));
  });

  it("does not offer uploads to viewers", async () => {
    mockApi({ ...signedInAs(viewerMe), "GET /api/v1/documents": page([]) });
    renderAt("/");
    expect(await screen.findByText("No documents yet.")).toBeInTheDocument();
    expect(screen.queryByLabelText("Upload documents")).not.toBeInTheDocument();
  });

  it("lists the review queue with reasons", async () => {
    mockApi({
      ...signedInAs(reviewerMe),
      "GET /api/v1/review/queue": page([
        { document: makeDocument(), extraction_version: 1, reasons: ["rule:total_mismatch", "missing:currency"], findings: [] },
      ]),
    });
    renderAt("/review");
    expect(await screen.findByText("Total mismatch")).toBeInTheDocument();
    expect(screen.getByText("Missing: Currency")).toBeInTheDocument();
  });
});

describe("review", () => {
  it("shows findings, confidence and evidence, and approves with a correction", async () => {
    const calls = mockApi({
      ...signedInAs(reviewerMe),
      ...documentRoutes(),
      "POST /api/v1/documents/doc-1/review": () => json(makeDocument({ status: "approved" })),
    });
    renderAt("/documents/doc-1");
    expect(await screen.findByText(/245.00 \+ 49.00 is not 295.00/)).toBeInTheDocument();
    expect(screen.getByText("not on page")).toBeInTheDocument();
    expect(screen.getByText("100%")).toBeInTheDocument();

    // Selecting a field highlights its evidence on the page image.
    await userEvent.click(screen.getByLabelText(/Invoice number/));
    expect(await screen.findByRole("img", { name: "Page 1" })).toBeInTheDocument();
    expect(document.querySelector(".highlight")).not.toBeNull();

    const total = screen.getByLabelText(/^Total/);
    await userEvent.clear(total);
    await userEvent.type(total, "294.00");
    await userEvent.type(screen.getByLabelText("Note"), "checked against the PDF");
    await userEvent.click(screen.getByRole("button", { name: "Approve" }));
    expect(await screen.findByText("Approved with your corrections.")).toBeInTheDocument();
    const review = calls.find((c) => c.key === "POST /api/v1/documents/doc-1/review");
    expect(JSON.parse(String(review?.init?.body))).toEqual({
      decision: "approve",
      corrections: { total: "294.00" },
      line_items: null,
      note: "checked against the PDF",
    });
  });

  it("sends edited line items", async () => {
    const calls = mockApi({
      ...signedInAs(reviewerMe),
      ...documentRoutes(),
      "POST /api/v1/documents/doc-1/review": () => json(makeDocument({ status: "approved" })),
    });
    renderAt("/documents/doc-1");
    const amount = await screen.findByLabelText("Line 1 Amount");
    await userEvent.clear(amount);
    await userEvent.type(amount, "246.00");
    await userEvent.click(screen.getByRole("button", { name: "Approve" }));
    await screen.findByText("Approved with your corrections.");
    const body = JSON.parse(String(calls.find((c) => c.key === "POST /api/v1/documents/doc-1/review")?.init?.body));
    expect(body.line_items[0].amount).toBe("246.00");
  });

  it("needs a note to reject", async () => {
    const calls = mockApi({
      ...signedInAs(reviewerMe),
      ...documentRoutes(),
      "POST /api/v1/documents/doc-1/review": () => json(makeDocument({ status: "rejected" })),
    });
    renderAt("/documents/doc-1");
    await userEvent.click(await screen.findByRole("button", { name: "Reject" }));
    expect(screen.getByRole("alert")).toHaveTextContent("Say why the document is rejected.");
    expect(calls.some((c) => c.key === "POST /api/v1/documents/doc-1/review")).toBe(false);
    await userEvent.type(screen.getByLabelText("Note"), "not our invoice");
    await userEvent.click(screen.getByRole("button", { name: "Reject" }));
    expect(await screen.findByText("Rejected.")).toBeInTheDocument();
  });

  it("is read-only for viewers", async () => {
    mockApi({ ...signedInAs(viewerMe), ...documentRoutes() });
    renderAt("/documents/doc-1");
    const total = await screen.findByLabelText(/^Total/);
    expect(total).toHaveAttribute("readonly");
    expect(screen.queryByRole("button", { name: "Approve" })).not.toBeInTheDocument();
  });

  it("shows deliveries", async () => {
    mockApi({
      ...signedInAs(reviewerMe),
      ...documentRoutes(makeExtraction({ findings: [], reasons: [], route: "auto_accept" })),
      "GET /api/v1/documents/doc-1": makeDetail({ status: "exported" }),
      "GET /api/v1/documents/doc-1/deliveries": [
        { target: "erp", status: "delivered", attempts: 1, external_id: "inv-V001-INV-2026-0042", remote_id: "9001",
          http_status: 204, last_error: null, delivered_at: "2026-11-27T10:02:00Z", created_at: "2026-11-27T10:02:00Z",
          updated_at: "2026-11-27T10:02:00Z" },
      ],
    });
    renderAt("/documents/doc-1");
    const panel = (await screen.findByRole("heading", { name: "Deliveries" })).closest("section");
    expect(within(panel as HTMLElement).getByText("#9001")).toBeInTheDocument();
    expect(within(panel as HTMLElement).getByText("Delivered")).toBeInTheDocument();
  });
});
