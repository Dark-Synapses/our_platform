export type KarenResponse = {
  answer: string;
  suggested_action: "contact" | "service_request" | null;
};

export class KarenBusyError extends Error {
  constructor(public readonly retryAfter: number) {
    super("Karen is busy.");
  }
}

export async function sendKarenLiveMessage(
  message: string,
): Promise<KarenResponse> {
  const controller = new AbortController();
  const timer = window.setTimeout(
    () => controller.abort(), 130000
  );

  try {
    const response = await fetch("/api/v1/karen/chat", {
      method: "POST",
      credentials: "same-origin",
      cache: "no-store",
      headers: {
        "Content-Type": "application/json",
      },
      body: JSON.stringify({ message }),
      signal: controller.signal,
    });

    if (response.status === 429 || response.status === 503) {
      const raw = response.headers.get("Retry-After");
      const seconds = raw === null ? NaN : Number(raw);
      if (Number.isFinite(seconds) && seconds > 0) {
        throw new KarenBusyError(Math.min(86400, Math.ceil(seconds)));
      }
    }

    if (!response.ok) {
      throw new Error("Karen is temporarily unavailable.");
    }

    const data = await response.json();

    if (
      !data ||
      typeof data.answer !== "string" ||
      !data.answer.trim() ||
      ![null, "contact", "service_request"].includes(
        data.suggested_action
      )
    ) {
      throw new Error("Invalid assistant response.");
    }

    return data;
  } finally {
    window.clearTimeout(timer);
  }
}
