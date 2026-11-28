import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { KarenBusyError, sendKarenLiveMessage } from "../../lib/karenLiveApi";
import { KarenChat } from "./KarenChat";

vi.mock("../../lib/karenLiveApi", async importOriginal => ({
  ...await importOriginal<typeof import("../../lib/karenLiveApi")>(),
  sendKarenLiveMessage: vi.fn(),
}));
const send = vi.mocked(sendKarenLiveMessage);
const answer = { answer: "Confirmed answer", suggested_action: null } as const;

beforeEach(() => {
  send.mockReset();
  Object.defineProperty(HTMLElement.prototype, "scrollTo", { configurable: true, value: vi.fn() });
});
afterEach(() => { cleanup(); vi.restoreAllMocks(); });

function openChat() {
  render(<MemoryRouter><KarenChat /></MemoryRouter>);
  fireEvent.click(screen.getByRole("button", { name: "Open Karen chat" }));
  return screen.getByRole("textbox", { name: "Ask Karen" });
}
function submit(input: HTMLElement, text: string) {
  fireEvent.change(input, { target: { value: text } });
  fireEvent.click(screen.getByRole("button", { name: "Send message" }));
}

describe("Karen chat recovery", () => {
  it("blocks cooldown, restores draft, and retries without duplicate visitor bubbles", async () => {
    const clock = vi.spyOn(Date, "now").mockReturnValue(100000);
    send.mockRejectedValueOnce(new KarenBusyError(5)).mockResolvedValueOnce(answer);
    const input = openChat();
    submit(input, "My question");
    await screen.findByText("Karen is busy. Please retry in 5 seconds.");
    expect(input).toHaveValue("My question");
    expect(screen.queryByText("My question")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Send message" }));
    expect(send).toHaveBeenCalledTimes(1);
    clock.mockReturnValue(105001);
    fireEvent.click(screen.getByRole("button", { name: "Send message" }));
    await screen.findByText(answer.answer);
    expect(send).toHaveBeenCalledTimes(2);
    expect(screen.getAllByText("My question")).toHaveLength(1);
  });
  it("restores draft on network error", async () => {
    send.mockRejectedValueOnce(new Error("offline"));
    const input = openChat();
    submit(input, "Retry me");
    await screen.findByText("Sorry, I couldn't respond just now. Please try again.");
    expect(input).toHaveValue("Retry me");
  });
  it("prevents overlapping submissions", async () => {
    let resolve!: (value: typeof answer) => void;
    send.mockImplementationOnce(() => new Promise(r => { resolve = r; }));
    const input = openChat();
    submit(input, "First question");
    fireEvent.change(input, { target: { value: "Second question" } });
    expect(screen.getByRole("button", { name: "Send message" })).toBeDisabled();
    fireEvent.submit(input.closest("form")!);
    expect(send).toHaveBeenCalledTimes(1);
    await act(async () => { resolve(answer); });
    expect(screen.getByText(answer.answer)).toBeInTheDocument();
  });
  it("limits input length and supports automatic text direction", () => {
    const input = openChat();
    expect(input).toHaveAttribute("maxlength", "2000");
    expect(input).toHaveAttribute("dir", "auto");
  });
});
