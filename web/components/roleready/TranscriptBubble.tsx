import { ConversationTurn, InterviewerTurnKind } from "@/lib/types";

interface TranscriptBubbleProps {
  turn: ConversationTurn;
  /** Render with a typing caret. Used by the live streaming bubble. */
  streaming?: boolean;
}

// Audio-mode plan: same event flow → same renderers. In voice mode we hide
// the bubble bodies behind a "captions" toggle but keep the coloured headers
// as a transcript timeline. No backend changes needed.
const KIND_STYLES: Record<
  InterviewerTurnKind,
  { label: string; container: string; header: string; accent?: string }
> = {
  speech: {
    label: "Interviewer",
    container: "border-[#17211b]/10 bg-white text-[#17211b]",
    header: "text-[#667169]",
  },
  nudge: {
    label: "Nudge",
    container: "border-amber-200 bg-amber-50 text-amber-950",
    header: "text-amber-800",
    accent: "💡",
  },
  test_case: {
    label: "Test case",
    container: "border-orange-200 bg-orange-50 text-orange-950",
    header: "text-orange-800",
    accent: "▶︎",
  },
  breakdown: {
    label: "Walkthrough",
    container: "border-sky-200 bg-sky-50 text-sky-950",
    header: "text-sky-800",
    accent: "✦",
  },
};

function payloadDetail(turn: ConversationTurn): string | null {
  const p = turn.payload;
  if (!p) return null;
  const angle = typeof p.angle === "string" ? p.angle : null;
  const reason = typeof p.reason === "string" ? p.reason : null;
  const value = turn.kind === "test_case" ? angle ?? reason : reason ?? angle;
  return value ? value.replace(/_/g, " ") : null;
}

export default function TranscriptBubble({ turn, streaming = false }: TranscriptBubbleProps) {
  if (turn.speaker === "candidate") {
    return (
      <div className="flex justify-end">
        <div className="max-w-[82%] rounded-lg rounded-br-sm bg-[#17211b] px-4 py-3 text-sm leading-relaxed text-white shadow-sm">
          <p className="whitespace-pre-wrap">{turn.text}</p>
        </div>
      </div>
    );
  }

  const kind: InterviewerTurnKind = turn.kind ?? "speech";
  const style = KIND_STYLES[kind];
  const detail = payloadDetail(turn);

  return (
    <div className="flex justify-start">
      <div
        className={`max-w-[88%] rounded-lg rounded-bl-sm border px-4 py-3 text-sm leading-relaxed shadow-sm ${style.container}`}
      >
        <div className="mb-1.5 flex items-center justify-between gap-3">
          <p className={`text-xs font-semibold uppercase tracking-[0.14em] ${style.header}`}>
            {style.accent ? `${style.accent} ` : ""}
            {style.label}
          </p>
          {detail && (
            <span
              className={`text-[10px] font-medium uppercase tracking-[0.14em] ${style.header}`}
            >
              {detail}
            </span>
          )}
        </div>
        <p className="whitespace-pre-wrap">{turn.text}</p>
        {streaming && (
          <span className="ml-0.5 inline-block h-3.5 w-0.5 animate-pulse bg-current align-middle" />
        )}
        {turn.guardrail && (
          <p className="mt-2 text-xs font-medium text-amber-700">
            Coaching mode: answer in your own words
          </p>
        )}
      </div>
    </div>
  );
}
