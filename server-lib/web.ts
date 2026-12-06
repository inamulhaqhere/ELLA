import { ThinkingLevel } from "@google/genai";
import { getGeminiClient, getGoogleKey } from "./providers.ts";

export type WebMode = "auto" | "always" | "off";

export type WebResult = {
  url: string;
  title: string;
  snippet: string;
  published?: string;
  source?: string;
};

export type GroundedResult = {
  text: string;
  sources: Array<{ n: number; title: string; url: string; domain: string }>;
  queries: string[];
};

const BROWSER_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/126.0.0.0 Safari/537.36";
const APP_UA = "ELLA-Personal-Assistant/2.0 (+https://github.com/inamulhaqhere/ELLA)";

export function decodeXmlEntities(s: string): string {
  return s
    .replace(/<!\[CDATA\[([\s\S]*?)\]\]>/g, "$1")
    .replace(/&amp;/g, "&")
    .replace(/&lt;/g, "<")
    .replace(/&gt;/g, ">")
    .replace(/&quot;/g, '"')
    .replace(/&#39;|&apos;/g, "'")
    .replace(/&nbsp;/g, " ")
    .replace(/&#(\d+);/g, (_, n) => String.fromCharCode(Number(n)))
    .replace(/<[^>]+>/g, " ")
    .replace(/\s+/g, " ")
    .trim();
}

export function extractHtmlText(html: string): { title: string; text: string; og: string } {
  const titleMatch = /<title[^>]*>([\s\S]*?)<\/title>/i.exec(html);
  const ogMatch = /<meta[^>]+property=["']og:image["'][^>]+content=["']([^"']+)["']/i.exec(html);
  const descMatch = /<meta[^>]+name=["']description["'][^>]+content=["']([^"']+)["']/i.exec(html);
  const cleaned = html
    .replace(/<(script|style|noscript|svg|nav|footer|form|head)[\s\S]*?<\/\1>/gi, " ")
    .replace(/<[^>]+>/g, " ")
    .replace(/&nbsp;/g, " ")
    .replace(/&amp;/g, "&")
    .replace(/&lt;/g, "<")
    .replace(/&gt;/g, ">")
    .replace(/&quot;/g, '"')
    .replace(/&#39;/g, "'")
    .replace(/\s+/g, " ")
    .trim();
  const body = descMatch?.[1] && !cleaned.includes(descMatch[1]) ? `${descMatch[1]}. ${cleaned}` : cleaned;
  return {
    title: decodeXmlEntities(titleMatch?.[1] ?? ""),
    text: body,
    og: ogMatch?.[1] ?? "",
  };
}

function domainOf(url: string): string {
  try {
    return new URL(url).hostname.replace(/^www\./, "");
  } catch {
    return "web";
  }
}

export function needsLiveWeb(query: string, mode: WebMode = "auto"): boolean {
  if (mode === "always") return true;
  if (mode === "off") return false;
  const q = query.trim().toLowerCase();
  if (!q || q.length < 3) return false;
  if (/^(hi|hello|hey|yo|ella|helo|hii+|assalam|salam|namaste|thanks|thank you|shukriya|bye|ok|okay|yes|no|haan|nahi)\b[.!?]*$/i.test(q)) {
    return false;
  }
  if (/https?:\/\/[^\s]+/i.test(q)) return true;
  if (/\b(search|google|look up|lookup|browse|internet|online|web|news|headline|weather|temperature|forecast|mausam|mosam|barish|rain|raining|garmi|sardi|thandi|dhoop|humid|humidity|aqi|air quality|wind|snow|storm|fog|dhund|climate|khabar|taaza|price|rate|cost|petrol|diesel|gold|silver|stock|crypto|bitcoin|btc|eth|ethereum|dollar|usd|pkr|eur|gbp|inr|aed|sar|exchange rate|score|match|cricket|psl|ipl|fifa|nba|winner|won|election|president|prime minister|ceo|latest|current|today|tomorrow|yesterday|this week|this month|right now|live|time in|kya time|2025|2026|2027|aaj|kal|abhi|kaun|kya rate|kitna|kitni)\b/i.test(q)) {
    return true;
  }
  if (/^(who is|who was|what is|what are|when is|when did|where is|how much|how many|tell me about)\b/i.test(q) && q.split(/\s+/).length >= 3) {
    return true;
  }
  return false;
}

function parseRssItems(xml: string, sourceLabel: string, limit = 6): WebResult[] {
  const out: WebResult[] = [];
  for (const m of xml.matchAll(/<item>([\s\S]*?)<\/item>/gi)) {
    const item = m[1];
    const title = decodeXmlEntities(/<title>([\s\S]*?)<\/title>/i.exec(item)?.[1] ?? "");
    const link = decodeXmlEntities(/<link>([\s\S]*?)<\/link>/i.exec(item)?.[1] ?? "");
    const desc = decodeXmlEntities(/<description>([\s\S]*?)<\/description>/i.exec(item)?.[1] ?? "");
    const pub = decodeXmlEntities(/<pubDate>([\s\S]*?)<\/pubDate>/i.exec(item)?.[1] ?? "");
    if (title && link) {
      out.push({
        url: link,
        title,
        snippet: desc && desc !== title ? desc : "",
        published: pub || undefined,
        source: sourceLabel,
      });
    }
    if (out.length >= limit) break;
  }
  return out;
}

const WEATHER_CODES: Record<number, string> = {
  0: "clear sky",
  1: "mainly clear",
  2: "partly cloudy",
  3: "overcast",
  45: "fog",
  48: "depositing rime fog",
  51: "light drizzle",
  53: "moderate drizzle",
  55: "dense drizzle",
  61: "light rain",
  63: "moderate rain",
  65: "heavy rain",
  71: "light snow",
  73: "moderate snow",
  75: "heavy snow",
  80: "rain showers",
  95: "thunderstorm",
};

const CITY_STOP_WORDS = new Set([
  "what", "whats", "what's", "how", "hows", "how's", "is", "are", "was", "will", "it", "be", "the", "a", "an",
  "current", "currently", "live", "today", "todays", "today's", "tomorrow", "tonight", "right", "now", "please",
  "tell", "me", "check", "give", "show", "get", "find", "know", "can", "you", "ella", "hey", "hi", "yo",
  "weather", "temperature", "temp", "forecast", "rain", "raining", "climate", "humidity", "humid", "wind",
  "aqi", "air", "quality", "snow", "storm", "fog", "sunny", "cloudy", "hot", "cold", "degree", "degrees",
  "time", "clock", "date", "zone",
  "mausam", "mosam", "barish", "garmi", "sardi", "thandi", "dhoop", "dhund", "hawa",
  "kaisa", "kaisi", "kaise", "hai", "hain", "ho", "hoga", "hogi", "raha", "rahi", "kitna", "kitni", "kya",
  "batao", "bata", "bataiye", "karo", "dekho", "abhi", "aaj", "kal", "ka", "ki", "ke", "ko", "se", "pe", "par",
  "me", "mein", "in", "at", "for", "of", "near", "around", "city", "shehar",
]);

function extractCityCandidates(query: string): string[] {
  const candidates: string[] = [];
  const prep = /\b(?:in|at|for|of|near|around|mein|me)\s+([a-zA-Z\u00C0-\u024F0-9\s,'-]{2,45})/i.exec(query);
  if (prep?.[1]) {
    const cleanedPrep = prep[1]
      .replace(/[?!.,]+/g, " ")
      .split(/\s+/)
      .filter((w) => w && !CITY_STOP_WORDS.has(w.toLowerCase()))
      .slice(0, 4)
      .join(" ")
      .trim();
    if (cleanedPrep.length >= 2) candidates.push(cleanedPrep);
  }

  const kaMatch = /([a-zA-Z\u00C0-\u024F\s'-]{2,40}?)\s+(?:ka|ki|ke|mein|me)\s+(?:weather|mausam|mosam|temperature|temp|barish|garmi|sardi|time)\b/i.exec(query);
  if (kaMatch?.[1]) {
    const cleanedKa = kaMatch[1]
      .replace(/[?!.,]+/g, " ")
      .split(/\s+/)
      .filter((w) => w && !CITY_STOP_WORDS.has(w.toLowerCase()))
      .slice(0, 4)
      .join(" ")
      .trim();
    if (cleanedKa.length >= 2) candidates.push(cleanedKa);
  }

  const words = query
    .replace(/[?!.,]+/g, " ")
    .split(/\s+/)
    .map((w) => w.trim())
    .filter((w) => w.length >= 2 && !CITY_STOP_WORDS.has(w.toLowerCase()));

  if (words.length >= 1) {
    candidates.push(words.slice(0, 3).join(" "));
    if (words.length >= 2) {
      candidates.push(words.slice(0, 2).join(" "));
      candidates.push(words[0]);
      candidates.push(words[words.length - 1]);
    }
  }
  return [...new Set(candidates.map((c) => c.trim()).filter((c) => c.length >= 2))];
}

async function geocodeCity(city: string): Promise<{ name: string; country?: string; admin1?: string; latitude: number; longitude: number; timezone?: string } | null> {
  const geoRes = await fetch(
    `https://geocoding-api.open-meteo.com/v1/search?name=${encodeURIComponent(city)}&count=1&language=en&format=json`,
    { signal: AbortSignal.timeout(4500) }
  );
  if (!geoRes.ok) return null;
  const geo = (await geoRes.json()) as {
    results?: Array<{ name: string; country?: string; admin1?: string; latitude: number; longitude: number; timezone?: string }>;
  };
  return geo.results?.[0] ?? null;
}

async function fetchLiveWeatherFact(query: string): Promise<string | null> {
  if (!/\b(weather|temperature|forecast|rain|raining|barish|mausam|mosam|garmi|sardi|thandi|dhoop|temp|humid|humidity|aqi|wind|snow|storm|fog|dhund|climate)\b/i.test(query)) {
    return null;
  }
  const candidates = extractCityCandidates(query);
  if (!candidates.length) return null;

  let place: Awaited<ReturnType<typeof geocodeCity>> = null;
  for (const c of candidates.slice(0, 4)) {
    try {
      place = await geocodeCity(c);
      if (place) break;
    } catch {
      // try next candidate
    }
  }

  if (place) {
    try {
      const wxRes = await fetch(
        `https://api.open-meteo.com/v1/forecast?latitude=${place.latitude}&longitude=${place.longitude}&current=temperature_2m,apparent_temperature,relative_humidity_2m,precipitation,weather_code,wind_speed_10m&daily=weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max&forecast_days=2&timezone=auto`,
        { signal: AbortSignal.timeout(5000) }
      );
      if (wxRes.ok) {
        const wx = (await wxRes.json()) as {
          current?: { temperature_2m?: number; apparent_temperature?: number; relative_humidity_2m?: number; precipitation?: number; weather_code?: number; wind_speed_10m?: number };
          daily?: { weather_code?: number[]; temperature_2m_max?: number[]; temperature_2m_min?: number[]; precipitation_probability_max?: number[] };
        };
        const cur = wx.current;
        if (cur && cur.temperature_2m != null) {
          const desc = WEATHER_CODES[cur.weather_code ?? 0] ?? "current conditions";
          const hi = wx.daily?.temperature_2m_max?.[0];
          const lo = wx.daily?.temperature_2m_min?.[0];
          const rainChance = wx.daily?.precipitation_probability_max?.[0];
          const tomHi = wx.daily?.temperature_2m_max?.[1];
          const tomLo = wx.daily?.temperature_2m_min?.[1];
          const tomDesc = WEATHER_CODES[wx.daily?.weather_code?.[1] ?? 0] ?? "";
          const label = [place.name, place.admin1 && place.admin1 !== place.name ? place.admin1 : "", place.country].filter(Boolean).join(", ");
          const f = Math.round((cur.temperature_2m * 9) / 5 + 32);
          return `Live Weather (${label}): ${cur.temperature_2m}°C (${f}°F), feels like ${cur.apparent_temperature}°C, ${desc}, humidity ${cur.relative_humidity_2m}%, wind ${cur.wind_speed_10m} km/h` +
            `${rainChance != null ? `, rain chance ${rainChance}%` : ""}` +
            `${hi != null && lo != null ? `, today high ${hi}°C / low ${lo}°C` : ""}` +
            `${tomHi != null && tomLo != null ? `. Tomorrow: ${tomDesc || "forecast"} ${tomLo}°C–${tomHi}°C` : ""}.`;
        }
      }
    } catch {
      // fall through to wttr.in backup
    }
  }

  // Secondary global weather backup via wttr.in
  for (const c of candidates.slice(0, 2)) {
    try {
      const res = await fetch(`https://wttr.in/${encodeURIComponent(c)}?format=j1`, {
        signal: AbortSignal.timeout(4500),
        headers: { "user-agent": BROWSER_UA },
      });
      if (!res.ok) continue;
      const data = (await res.json()) as {
        current_condition?: Array<{ temp_C?: string; temp_F?: string; FeelsLikeC?: string; humidity?: string; windspeedKmph?: string; weatherDesc?: Array<{ value?: string }> }>;
        nearest_area?: Array<{ areaName?: Array<{ value?: string }>; country?: Array<{ value?: string }> }>;
      };
      const cur = data.current_condition?.[0];
      if (!cur?.temp_C) continue;
      const area = data.nearest_area?.[0]?.areaName?.[0]?.value || c;
      const country = data.nearest_area?.[0]?.country?.[0]?.value || "";
      const cond = cur.weatherDesc?.[0]?.value || "current conditions";
      return `Live Weather (${area}${country ? `, ${country}` : ""}): ${cur.temp_C}°C (${cur.temp_F}°F), feels like ${cur.FeelsLikeC}°C, ${cond}, humidity ${cur.humidity}%, wind ${cur.windspeedKmph} km/h.`;
    } catch {
      // try next candidate
    }
  }

  return null;
}

async function fetchLiveCityTimeFact(query: string): Promise<string | null> {
  if (!/\b(time in|time at|local time|kya time|time kya|current time in|waqt)\b/i.test(query)) return null;
  const candidates = extractCityCandidates(query);
  for (const c of candidates.slice(0, 3)) {
    try {
      const place = await geocodeCity(c);
      if (!place?.timezone) continue;
      const now = new Date();
      const fmt = new Intl.DateTimeFormat("en-US", {
        timeZone: place.timezone,
        weekday: "short",
        month: "short",
        day: "numeric",
        hour: "2-digit",
        minute: "2-digit",
        hour12: true,
      }).format(now);
      return `Live Local Time (${place.name}${place.country ? `, ${place.country}` : ""}, ${place.timezone}): ${fmt}.`;
    } catch {
      // try next
    }
  }
  return null;
}

async function fetchLiveFxFact(query: string): Promise<string | null> {
  const m = /\b(\d+(?:\.\d+)?)?\s*(usd|dollar|dollars|eur|euro|gbp|pound|pkr|rupee|rupees|inr|aed|sar|cad|aud|jpy|cny)\b[\s\S]{0,25}\b(to|in|into|=|vs|rate)\b[\s\S]{0,15}\b(usd|dollar|pkr|rupee|rupees|inr|eur|euro|gbp|aed|sar|cad|aud|jpy|cny)\b/i.exec(query)
    || /\b(usd|eur|gbp|aed|sar)\s+(rate|in pakistan|today)\b/i.exec(query);
  if (!m) return null;
  const norm = (code: string) => {
    const c = code.toLowerCase();
    if (c.startsWith("dollar")) return "USD";
    if (c.startsWith("euro")) return "EUR";
    if (c.startsWith("pound")) return "GBP";
    if (c.startsWith("rupee")) return "PKR";
    return c.toUpperCase();
  };
  const amount = Number(m[1] || 1) || 1;
  const from = norm(m[2] || m[1] || "USD");
  const to = m[4] ? norm(m[4]) : "PKR";
  try {
    const res = await fetch(`https://open.er-api.com/v6/latest/${encodeURIComponent(from)}`, { signal: AbortSignal.timeout(5000) });
    if (!res.ok) return null;
    const data = (await res.json()) as { result?: string; time_last_update_utc?: string; rates?: Record<string, number> };
    const rate = data.rates?.[to];
    if (!rate) return null;
    const converted = (amount * rate).toFixed(2);
    return `Live Exchange Rate (${data.time_last_update_utc || "today"}): ${amount} ${from} = ${converted} ${to} (1 ${from} = ${rate.toFixed(4)} ${to}).`;
  } catch {
    return null;
  }
}

async function fetchLiveCryptoFact(query: string): Promise<string | null> {
  if (!/\b(bitcoin|btc|ethereum|eth|solana|sol|crypto|dogecoin|doge|xrp)\b/i.test(query)) return null;
  const ids: string[] = [];
  if (/\b(bitcoin|btc)\b/i.test(query)) ids.push("bitcoin");
  if (/\b(ethereum|eth)\b/i.test(query)) ids.push("ethereum");
  if (/\b(solana|sol)\b/i.test(query)) ids.push("solana");
  if (/\b(dogecoin|doge)\b/i.test(query)) ids.push("dogecoin");
  if (/\b(xrp|ripple)\b/i.test(query)) ids.push("ripple");
  if (!ids.length) return null;
  try {
    const res = await fetch(
      `https://api.coingecko.com/api/v3/simple/price?ids=${ids.join(",")}&vs_currencies=usd,pkr&include_24hr_change=true`,
      { signal: AbortSignal.timeout(5000) }
    );
    if (!res.ok) return null;
    const data = (await res.json()) as Record<string, { usd?: number; pkr?: number; usd_24h_change?: number }>;
    const lines = ids
      .filter((id) => data[id]?.usd != null)
      .map((id) => {
        const d = data[id];
        const chg = d.usd_24h_change != null ? ` (${d.usd_24h_change >= 0 ? "+" : ""}${d.usd_24h_change.toFixed(2)}% 24h)` : "";
        return `${id.toUpperCase()}: $${d.usd?.toLocaleString()}${chg}${d.pkr ? ` / PKR ${Math.round(d.pkr).toLocaleString()}` : ""}`;
      });
    return lines.length ? `Live Crypto Prices: ${lines.join(" · ")}` : null;
  } catch {
    return null;
  }
}

const SEARCH_CACHE_TTL_MS = 45_000;
const searchCache = new Map<string, { expiresAt: number; payload: { results: WebResult[]; facts: string[]; notes: string[] } }>();

export async function liveSearch(
  query: string,
  limit = 8
): Promise<{ results: WebResult[]; facts: string[]; notes: string[] }> {
  const cacheKey = `${limit}:${query.trim().toLowerCase()}`;
  const cached = searchCache.get(cacheKey);
  if (cached && cached.expiresAt > Date.now()) {
    return cached.payload;
  }

  const results: WebResult[] = [];
  const facts: string[] = [];
  const notes: string[] = [];

  for (const m of query.matchAll(/https?:\/\/[^\s,]+/g)) {
    try {
      const u = new URL(m[0]);
      results.push({ url: u.toString(), title: u.hostname, snippet: "Direct URL requested by user", source: "url" });
    } catch {
      // skip invalid URL
    }
  }

  const cleanQuery = query.replace(/https?:\/\/[^\s,]+/g, " ").trim() || query;

  const [wx, cityTime, fx, crypto, bingNews, gNews, wiki, ddg] = await Promise.all([
    fetchLiveWeatherFact(cleanQuery),
    fetchLiveCityTimeFact(cleanQuery),
    fetchLiveFxFact(cleanQuery),
    fetchLiveCryptoFact(cleanQuery),
    fetch(`https://www.bing.com/news/search?q=${encodeURIComponent(cleanQuery)}&format=rss&mkt=en-US`, {
      signal: AbortSignal.timeout(3200),
      headers: { "user-agent": BROWSER_UA, "accept-language": "en-US,en;q=0.9" },
    })
      .then(async (r) => (r.ok ? parseRssItems(await r.text(), "Bing News", limit) : []))
      .catch(() => {
        notes.push("Bing News unreachable");
        return [] as WebResult[];
      }),
    fetch(`https://news.google.com/rss/search?q=${encodeURIComponent(cleanQuery)}&hl=en-US&gl=US&ceid=US:en`, {
      signal: AbortSignal.timeout(3200),
      headers: { "user-agent": BROWSER_UA },
    })
      .then(async (r) => (r.ok ? parseRssItems(await r.text(), "Google News", limit) : []))
      .catch(() => {
        notes.push("Google News unreachable");
        return [] as WebResult[];
      }),
    fetch(`https://en.wikipedia.org/w/api.php?action=query&list=search&srsearch=${encodeURIComponent(cleanQuery)}&srlimit=${Math.min(limit, 5)}&format=json`, {
      signal: AbortSignal.timeout(3200),
      headers: { "user-agent": APP_UA },
    })
      .then(async (r) => {
        if (!r.ok) return [] as WebResult[];
        const j = (await r.json()) as { query?: { search?: Array<{ title: string; snippet: string }> } };
        return (j.query?.search ?? []).map((s) => ({
          url: `https://en.wikipedia.org/wiki/${encodeURIComponent(s.title.replace(/\s+/g, "_"))}`,
          title: s.title,
          snippet: decodeXmlEntities(s.snippet),
          source: "Wikipedia",
        }));
      })
      .catch(() => {
        notes.push("Wikipedia unreachable");
        return [] as WebResult[];
      }),
    fetch(`https://api.duckduckgo.com/?q=${encodeURIComponent(cleanQuery)}&format=json&no_html=1&skip_disambig=1`, {
      signal: AbortSignal.timeout(2800),
      headers: { "user-agent": APP_UA },
    })
      .then(async (r) => {
        if (!r.ok) return [] as WebResult[];
        const data = (await r.json()) as {
          AbstractURL?: string;
          Heading?: string;
          AbstractText?: string;
          RelatedTopics?: Array<{ FirstURL?: string; Text?: string }>;
        };
        const out: WebResult[] = [];
        if (data.AbstractURL && data.AbstractText) {
          out.push({ url: data.AbstractURL, title: data.Heading || cleanQuery, snippet: data.AbstractText, source: "DuckDuckGo" });
        }
        for (const rt of (data.RelatedTopics ?? []).slice(0, 3)) {
          if (rt.FirstURL && rt.Text) {
            out.push({ url: rt.FirstURL, title: rt.Text.slice(0, 72), snippet: rt.Text, source: "DuckDuckGo" });
          }
        }
        return out;
      })
      .catch(() => [] as WebResult[]),
  ]);

  if (wx) facts.push(wx);
  if (cityTime) facts.push(cityTime);
  if (fx) facts.push(fx);
  if (crypto) facts.push(crypto);

  // Interleave Bing News, Google News, Wikipedia, DDG so top results stay diverse & fresh
  const merged = [...results, ...bingNews, ...gNews.slice(0, 4), ...ddg, ...wiki];
  const seen = new Set<string>();
  const uniq: WebResult[] = [];
  for (const r of merged) {
    const key = r.url.split("#")[0];
    if (!seen.has(key)) {
      seen.add(key);
      uniq.push(r);
    }
  }
  const payload = { results: uniq.slice(0, limit), facts, notes };
  if (payload.results.length > 0 || payload.facts.length > 0) {
    if (searchCache.size > 64) {
      const oldestKey = searchCache.keys().next().value;
      if (oldestKey) searchCache.delete(oldestKey);
    }
    searchCache.set(cacheKey, { expiresAt: Date.now() + SEARCH_CACHE_TTL_MS, payload });
  }
  return payload;
}

export async function fetchPageExcerpts(urls: string[], maxPages = 3): Promise<Array<{ url: string; title: string; text: string }>> {
  const targets = urls.filter((u) => !u.includes("news.google.com/rss/articles/")).slice(0, maxPages);
  const pages: Array<{ url: string; title: string; text: string }> = [];
  await Promise.all(
    targets.map(async (url) => {
      try {
        const res = await fetch(url, {
          signal: AbortSignal.timeout(6000),
          headers: { "user-agent": BROWSER_UA, "accept-language": "en-US,en;q=0.9" },
        });
        if (!res.ok) return;
        const ct = res.headers.get("content-type") || "";
        if (!ct.includes("html") && !ct.includes("text")) return;
        const parsed = extractHtmlText((await res.text()).slice(0, 200_000));
        if (parsed.text.length >= 120) {
          pages.push({
            url: res.url || url,
            title: parsed.title || domainOf(url),
            text: parsed.text.slice(0, 2800),
          });
        }
      } catch {
        // ignore unreachable page
      }
    })
  );
  return pages;
}

export async function groundedGeminiAnswer(
  query: string,
  systemPrompt: string,
  history: Array<{ role: "system" | "user" | "assistant"; content: string }> = []
): Promise<GroundedResult | null> {
  if (!getGoogleKey()) return null;
  const ai = getGeminiClient();
  if (!ai) return null;

  // Run fast deterministic sensor checks (any city weather, local time, FX, crypto) alongside Google Search grounding
  const [wxFact, timeFact, fxFact, cryptoFact] = await Promise.all([
    fetchLiveWeatherFact(query),
    fetchLiveCityTimeFact(query),
    fetchLiveFxFact(query),
    fetchLiveCryptoFact(query),
  ]);
  const directFacts = [wxFact, timeFact, fxFact, cryptoFact].filter((x): x is string => Boolean(x));

  const hasUrls = /https?:\/\/[^\s]+/i.test(query);
  const tools: Array<Record<string, unknown>> = hasUrls
    ? [{ googleSearch: {} }, { urlContext: {} }]
    : [{ googleSearch: {} }];

  const sensorAddon = directFacts.length
    ? `\n\nVerified real-time sensor/API facts fetched right now:\n${directFacts.join("\n")}\nInclude these exact live numbers in your natural response.`
    : "";

  const contents = [
    ...history.slice(-6).map((m) => ({
      role: m.role === "assistant" ? "model" : "user",
      parts: [{ text: m.content }],
    })),
    {
      role: "user",
      parts: [
        {
          text:
            `${query}${sensorAddon}\n\n` +
            `Use Google Search grounding to verify current, accurate facts (today is ${new Date().toUTCString()}). ` +
            `Answer concisely in 1-3 natural spoken sentences matching the user's language, with exact numbers/dates where relevant, and do not read raw URLs aloud.`,
        },
      ],
    },
  ];

  for (let i = 0; i < 2; i++) {
    const model = i === 0 ? "gemini-4-hydrogen" : "gemini-3.1-flash-lite";
    const timeoutMs = i === 0 ? 7_500 : 11_000;
    try {
      const response = await Promise.race([
        ai.models.generateContent({
          model,
          contents,
          config: {
            systemInstruction: systemPrompt,
            tools,
            thinkingConfig: { thinkingLevel: ThinkingLevel.LOW },
          } as Record<string, unknown>,
        }),
        new Promise<never>((_, reject) => setTimeout(() => reject(new Error(`${model} grounded timeout`)), timeoutMs)),
      ]);

      const text = (response.text ?? "").trim();
      if (!text) continue;

      const meta = response.candidates?.[0]?.groundingMetadata as
        | {
            webSearchQueries?: string[];
            groundingChunks?: Array<{ web?: { uri?: string; title?: string } }>;
          }
        | undefined;

      const rawChunks = meta?.groundingChunks ?? [];
      const seen = new Set<string>();
      const sources: Array<{ n: number; title: string; url: string; domain: string }> = [];
      for (const c of rawChunks) {
        const uri = c.web?.uri;
        if (!uri || seen.has(uri)) continue;
        seen.add(uri);
        sources.push({
          n: sources.length + 1,
          title: (c.web?.title || domainOf(uri)).slice(0, 72),
          url: uri,
          domain: domainOf(uri),
        });
        if (sources.length >= 8) break;
      }

      return {
        text,
        sources,
        queries: meta?.webSearchQueries ?? [],
      };
    } catch {
      // retry with gemini-3.1-flash-lite
    }
  }

  if (directFacts.length) {
    return {
      text: directFacts.join(" "),
      sources: [],
      queries: [query],
    };
  }
  return null;
}

export async function buildLiveWebContext(query: string): Promise<{
  summaryText: string;
  facts: string[];
  results: WebResult[];
  sources: Array<{ n: number; title: string; url: string; domain: string }>;
}> {
  const { results, facts } = await liveSearch(query, 8);
  const directUrls = [...query.matchAll(/https?:\/\/[^\s,]+/g)].map((m) => m[0]);
  const urlsToRead = [...directUrls, ...results.map((r) => r.url)];
  const snippetCount = results.filter((r) => r.snippet.length >= 30).length;
  const maxPages = directUrls.length > 0 ? 2 : (facts.length > 0 || snippetCount >= 3 ? 0 : 2);
  const pages = maxPages > 0 ? await fetchPageExcerpts(urlsToRead, maxPages) : [];

  const lines: string[] = [];
  lines.push(`Current UTC time: ${new Date().toUTCString()}`);
  if (facts.length) {
    lines.push("DIRECT LIVE DATA:\n" + facts.join("\n"));
  }
  if (results.length) {
    lines.push(
      "LIVE SEARCH RESULTS:\n" +
        results
          .map((r, i) => `[${i + 1}] ${r.title}${r.published ? ` (${r.published})` : ""}${r.snippet ? ` — ${r.snippet}` : ""} [${r.source || domainOf(r.url)}]`)
          .join("\n")
    );
  }
  if (pages.length) {
    lines.push(
      "FETCHED PAGE EXCERPTS:\n" +
        pages.map((p) => `Source (${domainOf(p.url)}): ${p.title}\n${p.text.slice(0, 1400)}`).join("\n\n")
    );
  }

  const sources = results.slice(0, 8).map((r, i) => ({
    n: i + 1,
    title: r.title.slice(0, 72),
    url: r.url,
    domain: domainOf(r.url),
  }));

  return {
    summaryText: lines.join("\n\n"),
    facts,
    results,
    sources,
  };
}
