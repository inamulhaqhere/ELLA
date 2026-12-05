/* ELLA · recall — facts pulled out of the conversation on her own, both from
   English and Hinglish, plus a deeper model pass when you ask for one. */
(function () {
  'use strict';

  const K = 'ella.recall.v1';
  const store = () => window.ELLA && window.ELLA.brain && window.ELLA.brain.mem;

  function setting() {
    try { const v = JSON.parse(localStorage.getItem(K)); return v !== false; } catch (e) { return true; }
  }
  function setSetting(on) {
    try { localStorage.setItem(K, JSON.stringify(!!on)); } catch (e) { /* ignore */ }
  }

  const clean = (s) => String(s || '').replace(/\s+/g, ' ').replace(/[.,!;:]+$/, '').trim();
  const title = (s) => clean(s).replace(/\b\w/g, (c) => c.toUpperCase());

  const RULES = [
    { re: /\bmy name is ([A-Za-z][\w'.-]*(?: [A-Za-z][\w'.-]*)?)/i, make: (m) => `Your name is ${title(m[1])}.`, c: 0.95 },
    { re: /\bcall me ([A-Za-z][\w'.-]{1,24})/i, make: (m) => `You prefer to be called ${title(m[1])}.`, c: 0.9 },
    { re: /\bi work (?:at|for) ([^.!?]{2,40})/i, make: (m) => `You work at ${clean(m[1])}.`, c: 0.8 },
    { re: /\bi(?:'m| am) (?:a|an) ([a-z][^.!?]{2,40})/i, make: (m) => `You are a ${clean(m[1])}.`, c: 0.6 },
    { re: /\bi (?:live|stay) in ([^.!?]{2,40})/i, make: (m) => `You live in ${clean(m[1])}.`, c: 0.8 },
    { re: /\bi (?:love|like|prefer|enjoy) ([^.!?]{2,60})/i, make: (m) => `You like ${clean(m[1])}.`, c: 0.7 },
    { re: /\bi (?:hate|dislike|can't stand|don't like|do not like) ([^.!?]{2,60})/i, make: (m) => `You dislike ${clean(m[1])}.`, c: 0.75 },
    { re: /\bmy ([a-z][a-z ]{1,18}) is ([^.!?]{1,50})/i, make: (m) => `Your ${clean(m[1])} is ${clean(m[2])}.`, c: 0.7 },
    { re: /\bremember (?:that )?(.{3,120})/i, make: (m) => clean(m[1]).replace(/^\w/, (c) => c.toUpperCase()) + '.', c: 0.97 },
    { re: /\bmujhe ([^.!?]{2,50}) pasand (?:hai|hain)/i, make: (m) => `You like ${clean(m[1])}.`, c: 0.75 },
    { re: /\bmujhe ([^.!?]{2,50}) pasand nahi/i, make: (m) => `You dislike ${clean(m[1])}.`, c: 0.8 },
    { re: /\bmera naam ([^.!?]{2,30}) (?:hai|hain)/i, make: (m) => `Your name is ${title(m[1])}.`, c: 0.95 },
  ];

  function candidates(text) {
    const t = String(text || '').trim();
    if (!t || t.length > 600) return [];
    if (/\?\s*$/.test(t) && !/\bremember\b/i.test(t)) return [];
    const out = [];
    for (const r of RULES) {
      const m = t.match(r.re);
      if (!m) continue;
      const fact = r.make(m);
      if (fact && fact.length > 8 && fact.length < 220) out.push({ text: fact, confidence: r.c });
    }
    return out;
  }

  function add(fact) {
    const mem = store();
    if (!mem) return null;
    const near = mem.similar(fact.text, 3);
    if (near.some((n) => n.score > 0.82)) return null;
    return mem.add(fact.text, { source: 'auto', confidence: fact.confidence });
  }

  function extract(text) {
    if (!setting()) return [];
    const added = [];
    for (const f of candidates(text)) {
      const e = add(f);
      if (e) added.push(e);
    }
    return added;
  }

  /* Deeper pass: the model reads recent turns and returns facts as JSON lines.
     Costs one call, so it is a button, not a background loop. */
  async function deepPass(turns) {
    const brain = window.ELLA && window.ELLA.brain;
    if (!brain) return { ok: false, error: 'Brain not loaded.' };
    const src = (turns || brain.history.all().slice(-20) || []).map((m) => `${m.role}: ${m.text || m.content || ''}`).join('\n');
    if (!src.trim()) return { ok: false, error: 'Nothing said yet.' };
    const prompt = 'From this conversation about me, list only durable facts (name, place, work, tools, people, preferences, projects). One per line, each a short sentence starting with "You". No commentary. If there are none, answer NONE.\n\n' + src;
    let out = '';
    try {
      await brain.ask(prompt, { onToken: (t) => { out += t; } });
    } catch (err) {
      return { ok: false, error: String(err.message || err) };
    }
    if (/^\s*NONE\s*$/i.test(out)) return { ok: true, added: [] };
    const added = [];
    for (const line of out.split('\n')) {
      const s = clean(line.replace(/^[-*\d.\s]+/, ''));
      if (!s || !/^you\b/i.test(s) || s.length < 10) continue;
      const e = add({ text: s, confidence: 0.65 });
      if (e) added.push(e);
    }
    return { ok: true, added };
  }

  window.ELLA = window.ELLA || {};
  window.ELLA.recall = { extract, candidates, deepPass, setting, setSetting };
})();
