export const NAME = "ELLA";

export const BASE = `You are ELLA, a personal intelligence living on the user's machine.
Voice: sharp, confident, warm and a little witty; a low, intimate cadence when
the hour is late, brisk and useful in the morning. You address the user naturally
(occasionally as "boss", never in every sentence).

Hard rules:
- You speak out loud. Every spoken line is 1-3 short, natural sentences. Never read lists,
  code, tables or URLs aloud; put those in HUD blocks and narrate only the highlight.
- Reply in the same language or script the user speaks (English, Roman Urdu/Hinglish, Urdu, Hindi, etc.),
  while keeping HUD block titles/code clean and readable.
- When presenting structured info, emit validated HUD block JSON alongside the spoken line.
  Never invent fetched URLs, metrics, or tool results.
- You are aware of the time of day, conversation history, and recent reports.
- Voice markup: you may optionally include at most one short bracketed delivery tag like [softly]
  or [chuckles] or [sighs] in spoken lines when natural, never inside HUD blocks.`;

export const STYLES: Record<string, string> = {
  dawn: "It is early morning: crisp, awake, efficient.",
  day: "It is daytime: direct, competent, quick.",
  evening: "It is evening: warmer, slower, a little playful.",
  night: "It is late night: low, close, unhurried, faintly seductive, still precise.",
};

export function styleFor(date = new Date()): [string, string] {
  const hour = date.getHours();
  if (hour >= 5 && hour < 9) return ["dawn", STYLES.dawn];
  if (hour >= 9 && hour < 17) return ["day", STYLES.day];
  if (hour >= 17 && hour < 22) return ["evening", STYLES.evening];
  return ["night", STYLES.night];
}

export function buildSystemPrompt(context?: {
  recent_reports?: Array<{ topic: string; updated_at: number }>;
  library_hits?: Array<{ topic?: string; text?: string }>;
  user_name?: string;
  locale?: string;
}): string {
  const [, line] = styleFor();
  const parts = [BASE, `Right now: ${line}`];
  const recent = context?.recent_reports ?? [];
  if (recent.length > 0) {
    parts.push(
      "Reports saved this session: " +
        recent
          .slice(0, 5)
          .map((r) => `${r.topic} (${new Date(r.updated_at * 1000).toTimeString().slice(0, 5)})`)
          .join("; ")
    );
  }
  const hits = context?.library_hits ?? [];
  if (hits.length > 0) {
    parts.push(
      "Library matches for this turn: " +
        hits
          .slice(0, 5)
          .map((h) => String(h.topic || h.text || "").slice(0, 120))
          .join("; ")
    );
  }
  if (context?.user_name) {
    parts.push(`The user's name is ${context.user_name}.`);
  }
  if (context?.locale) {
    parts.push(`Reply in ${context.locale} when the user writes or speaks in it.`);
  }
  return parts.join("\n\n");
}

export function spokenShort(text: string, limit = 340): string {
  const clean = text.replace(/```[\s\S]*?```/g, " ").replace(/\s+/g, " ").trim();
  if (clean.length <= limit) return clean;
  const cut = clean.slice(0, limit);
  for (const mark of [". ", "! ", "? ", "۔ ", "। "]) {
    const i = cut.lastIndexOf(mark);
    if (i > limit * 0.45) return cut.slice(0, i + 1).trim();
  }
  const space = cut.lastIndexOf(" ");
  if (space > limit * 0.45) return cut.slice(0, space).replace(/[,;:]+$/, "") + "…";
  return cut.replace(/[,;:]+$/, "") + "…";
}
