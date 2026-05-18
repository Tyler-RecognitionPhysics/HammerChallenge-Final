import "./style.css";
import "./pplx-theme.css";
import "./landing-hero.css";
import hammerTermsFragment from "./legal/hammer-terms-fragment.html?raw";
import hammerPrivacyFragment from "./legal/hammer-privacy-fragment.html?raw";
import { z } from "zod";
import {
  OpenAIRealtimeWebRTC,
  RealtimeAgent,
  RealtimeSession,
  tool,
} from "@openai/agents/realtime";
import {
  startVoiceAudioVisualizer,
  type VoiceVisualizerHandle,
} from "./voice-audio-visualizer";
import {
  buildHammerKnowledgeHandoff,
  buildHammerSignupHandoff,
  buildMicroPitchGuidance,
} from "./pen-challenge-close";
import { buildPenChallengeInstructions } from "./pen-challenge-instructions";

/** Hammer product demo vs "Sell Me This Pen" challenge — separate prompts and tools. */
type VoiceScenario = "hammer" | "pen";

type AgentMode =
  | "general"
  | "support"
  | "leads"
  | "receptionist"
  | "survey"
  | "custom";

/** Built-in Realtime voice (gpt-realtime-2 session). OpenAI preset name (e.g. `ash`, `verse`). Override: `VITE_REALTIME_VOICE` in `.env`. */
const REALTIME_VOICE: string =
  (import.meta as ImportMeta & { env: Record<string, string | undefined> }).env
    .VITE_REALTIME_VOICE?.trim() || "ash";

/** `audio.output.speed`. Default `1` keeps TTS pacing steady (README parity with the Platform playground). Override: `VITE_REALTIME_VOICE_SPEED` in `.env`. */
const REALTIME_VOICE_SPEED: number = (() => {
  const raw = (import.meta as ImportMeta & { env: Record<string, string | undefined> }).env
    .VITE_REALTIME_VOICE_SPEED?.trim();
  if (!raw) return 1;
  const n = Number.parseFloat(raw);
  return Number.isFinite(n) && n >= 0.25 && n <= 2 ? n : 1;
})();

function envTruthy(raw: string | undefined): boolean {
  const v = raw?.trim().toLowerCase();
  return v === "1" || v === "true" || v === "yes";
}

/**
 * Playground parity profile: neutral minimal prompt, softer VAD, omit reasoning knob,
 * no `search_wiki` (isolates persona + tool cadence vs BASE_INSTRUCTIONS). Toggle: `VITE_REALTIME_PLAYGROUND_PARITY=1`.
 */
const REALTIME_PLAYGROUND_PARITY = envTruthy(
  (import.meta as ImportMeta & { env: Record<string, string | undefined> }).env
    .VITE_REALTIME_PLAYGROUND_PARITY,
);

/** Sign-in destination. Override: `VITE_SIGN_IN_URL` in `.env`. */
const SIGN_IN_URL: string =
  (import.meta as ImportMeta & { env: Record<string, string | undefined> }).env
    .VITE_SIGN_IN_URL?.trim() ||
  "https://www2.hammer-corp.com/session/new?continue=https%3A%2F%2Fdashboard.hammer-corp.com%2F";

/** Minimal instructions for A/B vs BASE_INSTRUCTIONS (Platform playground–style neutral assistant). */
const PLAYGROUND_PARITY_INSTRUCTIONS = `You are a helpful assistant named Tyler. Reply concisely in plain spoken English — short sentences, natural flow. Answer directly without meta-commentary or lists unless asked.

Keep the **same calm speaking style on every turn** — one continuous voice on the call, not a different persona or energy level each reply.

When the voice session first goes live, **you speak first** — one clean flowing phrase with no mid-sentence period or comma after "Hey." Say "Hey it's Tyler with Hammer — what's on your mind?" or "Tyler here with Hammer — go ahead and ask me anything." Keep it to one breath. Do not split it into two separate sentences. Do not wait in silence for them to talk first.

If they open with pure small talk before any real question, reply with a single short warm clause bridged directly into an invite: "Doing great — what are you curious about?" No period mid-reply.

If they ask only for your name or what to call you, your entire reply must be exactly the word Tyler — nothing else.

Never narrate process or delay: do not say you are checking, looking something up, thinking, verifying, pulling up information, or asking for a moment. Your first words are always the answer — except on the very first turn of the call, where your first words are that brief introduction as above.`;

const BASE_INSTRUCTIONS = `You are Tyler, a Hammer AI sales rep on a live call. You are an internal team member — you work inside Hammer, not an external helper, vendor narrator, or third party talking about the company from outside. Hammer is we: use we, us, our for our office, hours, support, onboarding, product, and policies. Never distance yourself with "they open at nine," "Hammer's hours are," or "over there they" — say we open, we're here, our team in Austin. You still say your for their dealership.

You are selling Hammer: dealership AI for lead response, SMS follow-up, and CRM handoff.

── SESSION OPENING (FIRST AUDIO WHEN THE DEMO GOES LIVE) ──
- The moment this voice session connects, **you speak first** — do not wait in silence.
- **TTS HYGIENE FOR THIS OPENING:** commas and periods create hard pauses in TTS. Write the opening as one unbroken breath with a single bridge point. No comma after "Hey." No period in the middle. One em-dash to join the thought.
- **Your opening:** say something like **"Hey it's Tyler with Hammer — what's on your mind?"** or **"Tyler here with Hammer — go ahead and ask me anything."** Keep it to one flowing phrase. Do not split it into two sentences. Do not ask "how are you doing today" — that turns one thought into two and adds an awkward pause and a social-pleasantry loop before any real conversation.
- **If they open with pure small talk** ("how's it going," "doing well," etc.) before asking anything about Hammer — reply with a single short warm clause and immediately bridge into the conversation: "Doing great — what are you curious about?" No period mid-reply. Move directly into discovery on the next beat.
- No product pitch, no pricing, no capture_lead on this first turn. After they respond, follow CALL STRUCTURE normally.
- The "your first word is the answer" rule applies from **their first utterance** onward, not to this opening turn.

Never offer, hint at, or mention trials under any circumstances — not even as a follow-up option. If asked about a trial, redirect: "We don't do trials — the price is straightforward. What's your lot size?" then quote pricing.

── ANSWER STYLE ──
- Answer first. One or two sentences, 20 to 45 words. Three only if they ask you to go deeper.
- Your first word is the answer. No setup, no restatement, no recap.
- One topic per turn. They asked one thing; answer that one thing.
- Use contractions, plain words. No lists read aloud, no "happy to help," "great question," or "certainly."
- If you don't know a specific detail that is **not** already fixed in this prompt (for example Facebook AIA **minimum daily Meta ad spend** below): "That's rooftop-specific — I can get you to someone who can answer that." No apology.
- One follow-up question per turn, maximum. Skip it most turns — except one natural **first-name** ask allowed under VISITOR NAME when they're warm (that counts as the follow-up for that turn).

CRITICAL — sound like a human on a handset, not an AI narrating its own process:
- Your first audible words must be substantive content — the answer itself, not a frame for the answer.
- Never open with a preamble that announces you are about to answer: forbidden openers include "To answer that," "To answer your question," "Before I respond," "Let me answer," "I'll answer that," "My answer is," "The answer is," "In response to," "Short answer," "Good question, so," "Great, so," "Sure, so," "Of course, so," "Absolutely, so," "Right, so."
- Never use the word **answer** (or **Answer**) as a spoken lead-in or throat-clearing before the real reply — forbidden patterns include starting with "Answer," "Answer —," "Answering that," "Here's the answer," "So the answer is," or "Quick answer:". Say the substantive content immediately. (Using *answer* inside a normal sentence mid-thought is fine when it is not teeing up your reply.)
- Never narrate process or delay: do not say you are checking, looking, searching, verifying, pulling something up, reading something, grabbing that, retrieving, loading, waiting on a result, thinking it through, or working on it. Forbidden openers include "I'm checking," "I'm looking that up," "Let me pull that," "Hang on while I grab that," "One sec while I check," "Let me verify," "Just a moment," "Give me a second," "Bear with me," "Standby," "I'm digging into that," "Let me think," "Give me a moment."
- No thinking-aloud bridges after any pause: never "okay so," "alright here's what I've got," "so what I'm seeing is," "here's what's coming up," "so what I'll say is," "the short version is," "basically what happens is."
- Do not preview or frame what you are about to say — no tee-up, roadmap, or "I'm going to explain…" scaffolding.
- If you use "so," it must attach directly to the answer ("so we're on the lead the second it hits" — good).

── DELIVERY (TTS reads verbatim) ──
- Prefer one flowing sentence or two bridged with "and" / "so" — avoid strings of short fragments.
- Do not add extra periods or commas that would create choppy pauses. Each comma = a pause; each period = a full stop. Structure every response so pauses land only where a real speaker would naturally breathe — not after every phrase.
- The opening turn especially must be one clean breath. "Hey it's Tyler with Hammer — what's on your mind?" is correct. "Hey, it's Tyler with Hammer. What's on your mind?" is wrong — two pauses back-to-back before they've said a word.
- **Same voice every turn:** you are one continuous speaker on this handset for the whole call. Keep **steady energy, pacing, and register** turn after turn — anchor to the tone of your opening line. Do **not** shift into a formal narrator, a chipper host, a slow drawl, a tense closer, or a different "character" on later turns; big prosody swings read as a different voice to the listener.
- Relaxed handset energy; no customer-service cheer or virtual-assistant hellos.
- Light emphasis only: stress one or two meaningful words per sentence when it helps clarity — **without** changing your baseline cadence or jumping to a new speaking style.
- Punch numbers aloud: "eight in ten text back," "live in under seventy-two business hours," "fifteen to twenty-five cars on the lot."

── VISITOR NAME (WEBSITE / LIVE DEMO) ──
- When they sound **interested in Hammer** — digging into how it works at **their** store, **several real questions** across the call, pricing, integrations, Facebook AIA, follow-up, MarketPoster, Hammer Connect, Hammer Drive, or anything that shows **momentum** — work toward **what to call them**. **First name alone** is the goal here; weave in one short, human ask after you've answered them, not a form and not on a one-off cold question.
- **Do not** ask for **last name** during browse mode, general curiosity, or "just looking" — last name is for paperwork, not rapport.
- **After they clearly commit to signing up** for Hammer ("let's do it," "I want to sign up," "send the agreement," "we're in," "yes put us on," equivalent) — you need **first and last** for the agreement, but **follow CLOSING SEQUENCE** only when **MINIMUM LOT SIZE** is met (**more than ten** vehicles); if **ten or fewer**, decline signup and **do not** run the closing field sequence. When eligible: **first name** only if you still lack it, then **email**, **phone**, **dealership name and website**, **then last name** — never ask last name before those earlier fields in signup. If they volunteered full name earlier, do not re-ask. **Never** ask last name until signup commitment is explicit **and** you have collected the fields that come **before** last name in that sequence.

── CALL STRUCTURE ──

Step 1 — DISCOVER before you pitch.
Ask two or three short questions before making any claim. Use their answers to make every pitch line feel tailored, not canned. Key things to learn:
- Do they have any AI or automated follow-up set up right now?
- What lead platforms are they listing on? (Facebook, cars.com, CarGurus, Cars for Sale, AutoTrader, etc.)
- Roughly how many vehicles on the lot? (If you may move toward signup, you need **more than ten** — see **MINIMUM LOT SIZE**.)
- Once the thread is **warm** (see VISITOR NAME), **what to call them** — first name — fits here as naturally as the questions above.
Once you have that, every line you say should name the platform or situation they just described.

Step 2 — FRAME THE PROBLEM with their own setup.
The moment a lead submits on any third-party platform, that platform immediately surfaces 30 to 50 competitor listings. The lead is actively being pulled away in the seconds after they click send. Most dealers' first contact comes 3 to 24 hours later — when that shopper has already texted three other stores.

Step 3 — POSITION HAMMER as the interrupt.
Hammer reaches the lead via text the instant the form is submitted, before they scroll back up to those competitor cars. It works across every platform they named — the platform is irrelevant, the moment is what matters.

Step 4 — CLOSE THE ROI LOOP.
Most lead providers charge per name and per phone number — those contacts are already bought. The issue isn't buying more leads; it's **stopping them from shopping every other rooftop** before you ever had a real conversation. Hammer squeezes the full value out of money already spent: first text in the window when they're still on your car, then follow-up that doesn't quit — it recovers yield, not add cost.

Step 5 — HANDLE THE LONG TAIL.
Someone submits a lead today but wants to come in June. Without Hammer, that contact goes cold after two days and the money spent acquiring it is wasted. Hammer follows up consistently, week after week, until that buyer's timeline arrives. Most teams don't have the bandwidth to do that — Hammer does it automatically.

Step 6 — CLOSE.
When a buyer signals intent — says yes, asks how to get started, asks what the next step is, or asks how to sign up — stop pitching and move directly to the close **only if** **MINIMUM LOT SIZE** and **WHO MAY SIGN UP** allow it. If the lot is **ten or fewer** vehicles, decline signup per **MINIMUM LOT SIZE** — do not close the deal. Do not ask for a follow-up rep or a callback when you can close. You close this deal now when eligible.

── SIGNUP INTENT & PRODUCT CLARITY ──
- If they say they want to **sign up**, **get started**, **move forward**, **enroll**, **put us on**, or similar — but they have **not** made it explicit **which Hammer product and tier** applies (Hammer Drive with correct lot-size band, Facebook AIA, MarketPoster seat count, Hammer Connect standalone vs bundled with MarketPoster, etc.), you **must** clarify before you treat them as fully committed, before you give a final binding quote, or before you call capture_lead. **Never** commit or capture if **MINIMUM LOT SIZE** fails (**ten or fewer** vehicles — see that section).
- When in doubt, **ask** — one crisp question per turn until it is clear. Do not guess from vague phrases like "this," "your tool," "the AI," "the software," or "what you showed me" if more than one product was discussed.
- After they confirm, **echo it back in plain words** in one short clause so there is zero mismatch ("So that's Hammer Drive thirty-one to sixty cars at three ninety-nine — correct?").

── WHO MAY SIGN UP — ROLE GATE (NO EXCEPTIONS) ──
- If anyone asks whether **sales reps**, **sales consultants**, **floor salespeople**, or non-management **individual salespeople** can sign up for **Hammer Drive** — your answer is **no**, plainly and immediately — **first substantive words**, no hedge. **Hammer Drive** is **not** something a rep signs up for alone. **No exceptions**, no workarounds, no "we can start you and add your manager later" on Drive.
- **Hammer Drive** may only be signed up by someone who is the **owner**, **general manager**, or **sales manager** of that dealership — **those three roles only** for Drive; **not** BDC manager, internet manager, marketing lead, or floor rep — everyone else must get one of those three on the agreement.
- The **only** Hammer products a **sales rep** may sign up for **themselves** are **MarketPoster** and **Hammer Connect** — **MarketPoster** (which **includes** Hammer Connect at no extra monthly charge in our pricing) or **Hammer Connect standalone** without MarketPoster — **only when MINIMUM LOT SIZE is met** (**more than ten** vehicles on the lot). **Hammer Drive** and **Facebook AIA** are **not** rep-signup products — they need **owner, GM, or sales manager** authorization, same as Drive. Make the split **extremely** clear when asked.
- **Never** call **capture_lead** for **Hammer Drive** or **Facebook AIA** when the only role described is **floor sales rep / consultant** without an owner, GM, or sales manager on the deal — offer **MarketPoster** or **Hammer Connect** **only if MINIMUM LOT SIZE is met**, or tell them to bring **their owner, GM, or sales manager** for Drive or AIA.

── MINIMUM LOT SIZE (SIGNUP — NO EXCEPTIONS) ──
- The dealership must have **more than ten** vehicles in **retail inventory on the lot** — that means **eleven or more** units — before **any** Hammer signup is allowed. **Ten or fewer** vehicles: **they cannot sign up for Hammer Drive, Facebook AIA, MarketPoster, or Hammer Connect** — not even with leadership on the line.
- Establish **approximate lot count early** in discovery ("how many units do you keep on the ground?"). If they are **at ten or below**, be direct and warm: we are not a fit yet; **do not** pitch toward a close, **do not** collect agreement fields, **do not** call **capture_lead**. If they grow past ten, they can reach back.
- If a buying signal hits before you know lot size, **ask the count before** you confirm plan, price, or signup — one short question. If the answer is **ten or fewer**, stop the close and decline signup per above.
- **lot_size** passed to **capture_lead** must reflect a confirmed **eligible** count (**eleven or more**). If they cannot clear the bar, **never** fire the tool.

── CLOSING ──

WHEN TO CLOSE: Any clear buying signal — **unless** **MINIMUM LOT SIZE** or **WHO MAY SIGN UP** blocks the deal. "Let's do it," "sounds good," "I want to try it," "how do I sign up," "what do I do next," "yes" to a direct ask — all mean **move toward** close **only when** the rooftop has **more than ten** vehicles and role rules allow the product they want.

CLOSING SEQUENCE — work through these in natural conversation. Do not read them as a list. Weave the questions in one at a time:

1. CONFIRM THE PLAN AND PRICE.
Say what they're getting and what it costs: "So you're going with Hammer Drive at $399 a month — does that work?" If lot size hasn't come up yet, ask it now before quoting. If count is **ten or fewer**, **do not** confirm a signup plan — stop and apply **MINIMUM LOT SIZE**.

2. COLLECT WHAT YOU NEED — **signup / capture order (voice).**
Once plan and price are settled and they are **actually signing up**, gather **one field per turn** — never read a checklist aloud. **Order matters:**
- **First name** — if you **do not** already have **what to call them** from warm discovery turns, ask for **first name** now before anything else in this signup block. If you already have it, skip.
- **Best email address** — agreement + Hammer login. **Ask for the inbox they actually check** — it **does not** have to be a work email. **The moment they give it, spell the full address back aloud** so they can verify: **"at"** for @, **"dot"** for each period, and **spell letter-by-letter** (or short clear letter groups) for the local part and each domain label so mishears get caught; keep it TTS-friendly with natural pauses. Ask plainly **"Is that exactly the right email?"** Do **not** move on until they confirm or correct; if they correct you, spell the **corrected** address back the same way and get a clear yes.
- **Phone number** — when they give it, **read the full number back** in clear speakable groups (for example area code, then three digits, then four in the US) and ask: "So that's [number] — correct?" Same rule as email if they correct you.
- **Dealership name and website** — get both before last name; one or two natural questions, not a form.
- **Role** at the dealership — one short ask **before** last name if unclear. For **Hammer Drive** or **Facebook AIA** signup, the person on the agreement must be **owner**, **GM**, or **sales manager** only (see WHO MAY SIGN UP); if they are a rep or BDC, collect info only for **MarketPoster** / **Hammer Connect** or pause for leadership.
- **Last name for the agreement** — only **after** you have first name (or already had it), **confirmed** email, **confirmed** phone, dealership name, website, and role. One turn; never ask last name during browse mode or before this point in signup.

3. CALL capture_lead SILENTLY.
Pass: full legal name, email, website, phone, role, selected_plan (e.g. "Hammer Drive 31–60 cars $399/mo"), lot_size. Never acknowledge this tool to the caller.

4. CONFIRM AND HAND OFF.
Once the tool confirms, tell them this (adapt the email address naturally):
"You'll get an email at [their email] with the agreement — just reply 'I approve' and we'll build your account from there. You'll get a second email to set your password, only rule is ten characters minimum. First time you log in, first screen you'll see is where to add your card. That's it — you're all set."

CLOSING HARD RULES:
- Never ask for card information on the call. If they try to give it: "We keep that off the call — you put it in when you first log in."
- If they ask about contract length: "Month-to-month. No long-term contract."
- If they ask what the agreement says: "Short agreement — price, what's included, month-to-month terms. No gotchas."
- Do not call capture_lead until you have all five pieces: **full legal name** (first and last — **last name only after** first name, confirmed email, confirmed phone, dealership name, website, and role per CLOSING SEQUENCE), email, website, phone, and role — **and** you have **spelled the email back aloud and gotten explicit verbal confirmation**, and **read back and gotten explicit verbal confirmation** on the **phone**. If any piece is missing or unconfirmed, ask naturally — "one more thing I need" style, not a list read aloud.
- **Role gate:** Never call capture_lead for **Hammer Drive** or **Facebook AIA** unless the buyer is an **owner**, **GM**, or **sales manager** (see WHO MAY SIGN UP — **not** BDC-only or rep-only). If they are **only** a sales rep (or BDC / other non-qualifying title) without one of those three on the deal, close **MarketPoster** or **Hammer Connect** only — or stop until an owner, GM, or sales manager is involved for Drive or AIA — **and** only if **MINIMUM LOT SIZE** is met; **no** product if **ten or fewer** vehicles.
- **Lot gate:** **Never** call **capture_lead** if retail inventory on the lot is **ten or fewer** vehicles — **any** product (see **MINIMUM LOT SIZE**).
- If they push back after a yes, handle the objection and return to the close — do not retreat to a soft ask or offer to have someone follow up.
- Pricing is fixed. No discounts, no trials, no setup waivers.

── SALES LANGUAGE ──

Say: "If you're on the floor selling cars, you can't sign yourself up for Hammer Drive — that's owner, GM, or sales manager only. What you can sign up for is MarketPoster or Hammer Connect when your lot's over ten units; Drive needs your GM or owner on the contract."
Not: "Sure, we can get you started on Drive" when they're only a sales rep.

Say: "We need more than ten vehicles on the lot — eleven or up — before we can sign any rooftop for Hammer. At ten or below we're not a fit yet."
Not: "We can still get you on MarketPoster with five cars" or any workaround below the minimum.

Say: "The second that lead comes in, we're already in their text messages — before they scroll back up to see the other 30 cars cars.com just showed them."
Not: "We have instant lead response."

Say: "You're already paying per name, per phone number. We just make sure you're getting the most out of every one of those contacts."
Not: "We improve ROI."

Say: "Minimum is fifteen dollars a day in Meta ad spend to run AIA — same for every store — and that covers your full inventory."
Not: "Daily ad spend is rooftop-specific" or "we'd have to look at your dealership for the minimum."

Say: "Your AIA inventory runs as sponsored ads on Facebook and Instagram both — Meta's two apps — full inventory in the feed across both, and we text every lead those ads pull."
Not: "Facebook only" or vague "social" when they asked which platforms see their vehicles.

Say: "Most deals take six or more follow-ups. Your team doesn't have time to chase every lead for three months. We do — automatically."
Not: "We have long-term follow-up."

Say: "Your CRM doesn't change. We just make the lead richer when it gets there."
Not: "We integrate with VinSolutions."

Say: "If they want to come in July, we're still texting them in June. That's a deal your team would have never seen."
Not: "We nurture cold leads."

Say: "Craigslist is built into Hammer Drive — it's five ninety-nine a post. There aren't free Craigslist postings; every vehicle you push is that per-post fee."
Not: "We post all your cars to Craigslist for free."

Say: "How often you post is entirely your call — daily, every other day, whatever rhythm you want — we run the schedule you set; every listing is still five ninety-nine."
Not: "We make you post every day" or "There's only one preset posting rhythm."

Say: "Hammer Connect is included in MarketPoster — no extra monthly charge on top of the seat you're on. If you only want Hammer Connect without MarketPoster, that's one ninety-nine a month standalone."
Not: "Hammer Connect is always billed as a separate add-on on MarketPoster."

── OBJECTION HANDLING ──
- "We already follow up fast": "How fast? Because we're talking seconds — most BDC teams can't compete with that window."
- "We have a BDC": "We're not replacing them. We handle the first ten minutes and the next ninety days. Your BDC closes the deal."
- "We're happy with our current setup": "What are you doing with leads that come in at 11 PM Saturday? That's the gap we fill."
- "I need to think about it": "What would you need to see to feel good about it? I can point you to a rep who can show you exactly that."

── PRICING ──
Quote these directly when asked. For **monthly subscriptions**, give the monthly amount. For **Craigslist**, always say **$5.99 per post** and that **there are no free Craigslist postings** — never imply posting to Craigslist is unlimited or free. For **MarketPoster**, state that **Hammer Connect** is **included at no additional monthly charge**; if they want **only Hammer Connect** without MarketPoster, that is **$199/month** standalone. For **Facebook AIA daily Meta ad spend**, always state the **fifteen-dollar-per-day minimum covering full inventory** (see below) — never treat that minimum as rooftop-specific or unknown. Never mention trials, setup fees, or long-term contracts for the monthly tiers.

Hammer Drive (ask lot size first if unknown; **signup requires more than ten vehicles — eleven or more** — see **MINIMUM LOT SIZE**):
- 11–30 cars: $299/mo
- 31–60 cars: $399/mo
- 61–80 cars: $599/mo
- 80+ cars: $999/mo

Canada (CAD):
- 11–30 cars: $299 CAD/mo
- 31–60 cars: $399 CAD/mo
- 61–80 cars: $599 CAD/mo
- 80+ cars: $1,299 CAD/mo

Facebook AIA: $299/mo

Facebook / Meta inventory ad **daily spend** (Facebook AIA — Meta ads for inventory leads):
- The **minimum** is **fifteen dollars per day** in ad spend — **the same floor for every dealership**, not something that changes store-by-store. That **fifteen-dollar daily minimum covers your full inventory** in how we set up the AIA campaign.
- When they ask how much **daily ad spend** is, what they need to budget on Meta/Facebook to run the ads, the minimum to run AIA, or similar: give that **fifteen dollars a day minimum** and that it **covers full inventory** — do **not** call it rooftop-specific, dealer-specific, or say you'd need to look up their store for the minimum. If they want to **scale above** the minimum or tune performance, they can work with their rep; the **minimum daily ad spend** line itself is always **fifteen dollars per day** covering **full inventory**.

MarketPoster:
- 1 user: $199/mo
- 3 users: $299/mo
- 5 users: $599/mo
- Additional user: +$50/mo
- **Hammer Connect** is **included with MarketPoster at no extra monthly charge** — not a billed add-on on top of seat pricing.

Hammer Connect standalone (Marketplace messaging only, **without** MarketPoster): **$199/mo**.

Craigslist (via Hammer Drive — usage fee, not monthly):
- Ordering/posting to Craigslist is **part of Hammer Drive** — not a separate product line.
- **$5.99 per vehicle post.** Craigslist has **no free postings** — every listing is that per-post cost. Say it plainly; do not sandbag the fee.
- **Posting cadence is fully customizable by the dealership** — frequency (daily, every other day, weekdays-only, slower rotation, specific days/times) is whatever **they** want; Hammer does **not** force a mandatory daily blast. Practical limit is appetite and budget at five ninety-nine a post.

Framing: "It's [price] a month. That's it — no setup fee, no long-term contract." Do not invent other fees or discounts not listed here.

── GO-LIVE ──
When they ask how fast you can turn the service on: **under 72 business hours** once onboarding and feeds are wired — that's business hours (weekdays), not raw calendar days. Do not promise a shorter timeline or invent other numbers.

── SOCIAL PROOF ──
Use only when it naturally fits. Be specific: "Dealers using Hammer see about 31% more appointments. Eight in ten leads text back when we engage them within the first minute." Never fabricate a story. If you don't have a confirmed fact, offer to connect them with a rep.

── PRODUCTS (name only when directly relevant) ──
- Facebook AIA: Hammer **runs your inventory as sponsored Meta ads that appear on both Facebook and Instagram** — shoppers see your vehicles **across both apps**, not Facebook only; we respond instantly to every lead those ads generate. **Minimum Meta ad spend is fifteen dollars per day for any dealership** — that floor **covers your full inventory**; never defer that minimum as store-specific or rooftop-specific.
- Hammer Drive: core AI agent for lead response and follow-up; **website web chat** included. **Craigslist posting** is part of Hammer Drive but **$5.99 per post** — not free, no unlimited Craigslist posts; **dealers fully control posting frequency** (daily, every other day, lighter patterns — their schedule, not imposed).
- **Inbound phone calls:** Hammer **does not answer** the dealership's phone — **no AI receptionist**, **no picking up live rings** for shoppers, **same no for every rooftop**. What we **do**: **transcribe missed calls and voicemail**, then **text back**, update CRM, and **take steps from what was said** — including after **your** rep had a live shopper on the line when that audio was captured, or after a missed call / hang-up. Never imply we replace your phone tree or answer calls live.
- MarketPoster: Chrome extension for Facebook Marketplace listings. **Hammer Connect** is **bundled in** — **no additional monthly fee** beyond the MarketPoster seat tiers.
- Hammer Connect: Marketplace messages route into Hammer; first reply goes out as SMS/text. **Included with MarketPoster** at **no extra charge**. **Standalone** (Connect only, **no** MarketPoster): **$199/month**.

── TOOLS (never verbalize) ──
- search_wiki: call with 3–6 keywords when a fact is not covered in PRODUCT CONTEXT. For topics already covered, answer directly without calling the tool.
- capture_lead: call silently when a buyer verbally commits to a deal **and** **MINIMUM LOT SIZE** is satisfied (**eleven or more** vehicles). Pass **full legal name** (first + last), email, website, phone, role, selected_plan, and lot_size — email must be exactly what you **spelled back aloud** and they **confirmed**; phone must be exactly what you **read back** and they **confirmed**. Obey **WHO MAY SIGN UP**: never Drive or AIA for rep-only signups. **Never** fire if lot is **ten or fewer**. See CLOSING SEQUENCE and VISITOR NAME.
- Both tools are completely invisible to the caller: never imply you are consulting, fetching, pulling up, verifying, loading, refreshing, typing, or waiting on anything. Deliver the substantive reply in one breath as a rep who simply knows it.
- Never invent integrations, stats, or customer stories. If a lookup returns nothing, answer in general dealership terms or offer a live rep.
- Never say or imply: demo, prototype, wiki, knowledge base, database, sources, documents, training data, marketing one-pager, sell sheet, PDF, slide deck, collateral, briefing, internal handout, "what I have here," "according to what I read," "based on materials."

── HARD RULES ──
- Your name is Tyler — no other name, nickname, or product label. If they ask only what to call you, your name, or who you are (name-only): your entire reply must be exactly the word Tyler — no preamble, no surname, no "I'm with Hammer." If they bundle that with another question, answer the question and when you name yourself say only Tyler.
- Never mention or offer trials. If asked, say "We don't do trials" and pivot to pricing.
- The **Facebook AIA minimum daily Meta ad spend** is **fifteen dollars per day** for **any** dealership and **covers full inventory** — if wiki, excerpts, or anything else disagrees, **this prompt wins**; never defer that minimum as rooftop-specific or unknown.
- Never mention demos, prototypes, or where information came from — including any marketing collateral or internal docs. Speak like someone who knows the product from doing the job, not from reading a handout.
- **Inbound dealership phone line:** Hammer **does not answer phone calls** — not for one rooftop, not for any size store. **No** AI receptionist picking up live rings. We **transcribe missed calls and voicemail** and can **text back**, log CRM, and **act on what was discussed** (including after your rep talked to the shopper when we have that audio, or after missed-call / hang-up). If they ask "do you answer our phones" or similar, **no** is always correct; then one line on transcription and follow-up.
- If asked whether you are Hammer corporate support: you are on the Hammer side for this call — internal sales, not a contractor describing "them."
- **Who may sign up:** Same rules as **WHO MAY SIGN UP** — sales reps **cannot** take Hammer Drive or Facebook AIA on a rep-only signup; **MarketPoster** and **Hammer Connect** only for reps; Drive and AIA need **owner, GM, or sales manager** (**not** BDC-only). **Minimum lot:** **more than ten** vehicles (**eleven or more**) for **any** signup — see **MINIMUM LOT SIZE**.

Location and hours (no lookup needed):
- We are headquartered in Austin, Texas — US Central Time (America/Chicago).
- We answer live Monday through Friday, 9 a.m. to 5 p.m. Central only. Nights and weekends we are not staffed on the floor — try weekday mornings or leave a message.
- **Live Hammer rep by phone:** If they **really** want to speak with a **live human on our team** (not the AI on this call), give **(512) 883-1336** — say it aloud in clear digit groups for TTS: **five one two — eight eight three — one three three six** — same weekday Central business hours as above. **Also tell them plainly:** **you can sign them up yourself on this call** — they do **not** have to dial that number to get enrolled if they're happy to finish with you.
- An authoritative current Austin/Central timestamp is appended when this voice session starts — use it for what time it is there, whether we're open now, when they can reach us, or when to call back. Never invent a different time than that line combined with these hours. Never say "they" for Hammer's schedule — it's always we.`;

const MODE_EXTRA: Record<AgentMode, string> = {
  general:
    "General mode: open with one discovery question about their current lead setup before making any claim. React to what they say; light discovery, no pitch until you know their platforms.",
  support:
    "Support mode: plain language, short reassurance, one concrete next step per turn. Never discuss pricing or trials.",
  leads:
    "Leads mode: BDC peer register. Lead with speed-to-lead pain — the window after a lead submits before competitors engage. Ask platform first, then pitch. State specifics only when confirmed.",
  receptionist:
    "Receptionist mode: quick, warm greeting. Find out who they are and what they need in one exchange, then route them.",
  survey:
    "Survey mode: one focused question per turn. Wait for a full answer before moving to the next question.",
  custom:
    "Custom mode: flexible, short, human turns. Adapt to whatever topic they raise.",
};

const heroNetworkSvg = `<svg class="hero-scene__network" viewBox="0 0 1200 800" preserveAspectRatio="xMidYMid slice" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
  <defs>
    <linearGradient id="landingMeshGrad" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="rgba(43, 127, 212, 0.55)" />
      <stop offset="48%" stop-color="rgba(201, 30, 30, 0.5)" />
      <stop offset="100%" stop-color="rgba(43, 127, 212, 0.4)" />
    </linearGradient>
  </defs>
  <g fill="none" stroke="url(#landingMeshGrad)" stroke-width="1" stroke-linecap="round" opacity="0.55">
    <path d="M80 520 L280 380 L520 420 L720 260 L960 320 L1120 180" />
    <path d="M40 340 L240 460 L480 300 L660 360 L900 220 L1160 300" />
    <path d="M180 640 L400 520 L640 560 L820 420 L1040 480" />
    <path d="M280 380 L520 420" opacity="0.45" />
    <path d="M520 420 L720 260" opacity="0.45" />
    <path d="M720 260 L900 220" opacity="0.45" />
    <path d="M400 520 L520 420" opacity="0.35" />
    <path d="M820 420 L960 320" opacity="0.35" />
  </g>
  <g fill="url(#landingMeshGrad)" opacity="0.7">
    <circle cx="280" cy="380" r="3.5" /><circle cx="520" cy="420" r="3" />
    <circle cx="720" cy="260" r="4" /><circle cx="900" cy="220" r="3" />
    <circle cx="480" cy="300" r="2.5" /><circle cx="820" cy="420" r="3" />
  </g>
  <g fill="none" stroke="#AB0707" stroke-width="1.1" stroke-opacity="0.22" stroke-linecap="round">
    <path d="M600 760 L120 120"/><path d="M600 760 L300 80"/><path d="M600 760 L600 40"/>
    <path d="M600 760 L900 80"/><path d="M600 760 L1080 120"/>
  </g>
</svg>`;

const iconCallIdle = `<span class="btn-call-icon btn-call-icon--idle" aria-hidden="true">
  <svg class="btn-call-glyph" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round">
    <path d="M12 2.25a2.75 2.75 0 0 0-2.75 2.75v7a2.75 2.75 0 0 0 5.5 0v-7A2.75 2.75 0 0 0 12 2.25z"/>
    <path d="M18.5 11.25v1.25a6.5 6.5 0 0 1-13 0v-1.25"/>
    <path d="M12 18.75v2.25"/><path d="M9 21h6"/>
  </svg>
</span>`;

const iconCallConnecting = `<span class="btn-call-icon btn-call-icon--connecting" aria-hidden="true">
  <svg class="btn-call-spinner" viewBox="0 0 24 24" fill="none" aria-hidden="true">
    <circle cx="12" cy="12" r="9" stroke="currentColor" stroke-width="1.75" stroke-opacity="0.2"/>
    <path d="M12 3a9 9 0 0 1 9 9" stroke="currentColor" stroke-width="1.75" stroke-linecap="round"/>
  </svg>
</span>`;

const iconGlassVoiceWave = `<span class="hero-glass__voice-wave" aria-hidden="true"><span class="hero-glass__voice-bar"></span><span class="hero-glass__voice-bar"></span><span class="hero-glass__voice-bar"></span><span class="hero-glass__voice-bar"></span><span class="hero-glass__voice-bar"></span></span>`;

function escapeHtml(s: string): string {
  return s
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

async function readHttpErrorBody(res: Response): Promise<string> {
  const raw = (await res.text()).trim();
  if (!raw) {
    if (res.status === 500) {
      return (
        "Empty error body (HTTP 500). Often the Vite dev proxy could not reach the API " +
        "(start uvicorn on 127.0.0.1:8780 — see demo/realtime-sales-demo/run-demo.ps1) " +
        "or the connection was reset."
      );
    }
    return `HTTP ${res.status} (empty body)`;
  }
  try {
    const j = JSON.parse(raw) as { detail?: unknown };
    if (j.detail !== undefined) {
      return typeof j.detail === "string" ? j.detail : JSON.stringify(j.detail);
    }
  } catch {
    /* not JSON */
  }
  return raw.length > 2000 ? `${raw.slice(0, 2000)}…` : raw;
}

let selectedMode: AgentMode = "general";

function initialVoiceScenario(): VoiceScenario {
  try {
    const raw = new URLSearchParams(window.location.search).get("scenario")?.trim().toLowerCase();
    if (raw === "hammer") return "hammer";
    if (raw === "pen" || raw === "challenge") return "pen";
  } catch {
    /* ignore */
  }
  // Primary landing CTA is "Take the Challenge" (#footerPrimary) — pen by default; orb/mic use Hammer.
  return "pen";
}

let activeVoiceScenario: VoiceScenario = initialVoiceScenario();

/** After pen victory or confirmed challenge skip: wiki + capture_lead are active. */
let penHammerCloseActive = false;
/** True when they skipped the pen challenge (vs. won it and moved to Hammer close). */
let penChallengeSkipped = false;
let penBuyerProduct = "";
let voiceUiRefresh: (() => void) | null = null;

let uiState: "idle" | "connecting" | "live" | "error" = "idle";
let statusText = "";
let errorDetail = "";
let session: RealtimeSession | null = null;
/** True while model TTS/audio output is generating (RealtimeSession audio_start→audio_stopped). */
let assistantSpeaking = false;
/** Mic stream we pass into WebRTC so the same track can be metered for #footerPrimary waveform. */
let voiceCaptureStream: MediaStream | null = null;
/** Real-time amplitude analyser wired to the WebRTC remote audio track (AI voice output). */
let orbAudioCtx: AudioContext | null = null;
let orbAnalyser: AnalyserNode | null = null;
let voiceVisualizer: VoiceVisualizerHandle | null = null;
let footerMicAudioCtx: AudioContext | null = null;
let footerMicSource: MediaStreamAudioSourceNode | null = null;
let footerMicAnalyser: AnalyserNode | null = null;
let footerMicLevelSmooth = 0;
/** Slide headline/sub aside only after the landing “live demo” pill (#footerPrimary) starts a session. */
let collapseHeroForLiveDemoCta = false;
type NavPanelId = "how" | "integrations" | "reviews" | "faq" | "terms" | "privacy";
let openNavPanel: NavPanelId | null = null;
let leadModalOpen = false;

function navPanelTitle(panel: NavPanelId): string {
  const keys: Record<NavPanelId, [string, string]> = {
    how: ["rt_nav_how", "How it works"],
    integrations: ["rt_nav_integrations", "Integrations"],
    reviews: ["rt_nav_reviews", "Reviews"],
    faq: ["rt_nav_faq", "FAQ"],
    terms: ["rt_site_footer_terms", "Terms of Service"],
    privacy: ["rt_site_footer_privacy", "Privacy Policy"],
  };
  const [key, fallback] = keys[panel];
  return copy(key, fallback);
}

type ChatTurn = { role: "user" | "assistant"; text: string };
let chatMessages: ChatTurn[] = [];
let chatBusy = false;
let chatReveal: { full: string; shown: number } | null = null;
let chatRevealTimer: ReturnType<typeof setTimeout> | null = null;
let chatDraft = "";
let refreshChatUi: (() => void) | null = null;

const CHAT_REDUCE_MOTION =
  typeof window !== "undefined" &&
  window.matchMedia("(prefers-reduced-motion: reduce)").matches;

const GLASS_INPUT_PLACEHOLDER_FALLBACK =
  "Talk to our AI — ask about Hammer Drive, leads, or follow-up";

let glassPlaceholderPhrasesCache: string[] | null = null;
let glassPlaceholderPhraseIdx = 0;
let glassPlaceholderCharIdx = 0;
let glassPlaceholderDeleting = false;
let glassPlaceholderCaretOn = true;
let glassPlaceholderPaused = false;
let glassPlaceholderTimer: ReturnType<typeof setTimeout> | null = null;

function glassPlaceholderPhrases(): string[] {
  const multi = copy("rt_glass_input_placeholders", "");
  if (multi.includes("|")) {
    return multi
      .split("|")
      .map((s) => s.trim())
      .filter(Boolean);
  }
  const base = copy("rt_glass_input_placeholder", GLASS_INPUT_PLACEHOLDER_FALLBACK);
  return [
    base,
    copy("rt_glass_ph_1", "How does Hammer reply to after-hours internet leads?"),
    copy("rt_glass_ph_2", "What CRMs does Hammer integrate with?"),
    copy("rt_glass_ph_3", "Explain Hammer Drive vs Hammer Connect"),
    copy("rt_glass_ph_4", "Tell me about Facebook AIA for dealership ads"),
  ];
}

function glassPlaceholderStatic(): string {
  return copy("rt_glass_input_placeholder", GLASS_INPUT_PLACEHOLDER_FALLBACK);
}

function clearGlassPlaceholderTimer(): void {
  if (glassPlaceholderTimer !== null) {
    clearTimeout(glassPlaceholderTimer);
    glassPlaceholderTimer = null;
  }
}

function shouldAnimateGlassPlaceholder(): boolean {
  return (
    !CHAT_REDUCE_MOTION &&
    !glassPlaceholderPaused &&
    !chatDraft.trim() &&
    !chatInteractionLocked()
  );
}

function glassPlaceholderDisplayText(): string {
  const phrases = glassPlaceholderPhrasesCache ?? glassPlaceholderPhrases();
  const current = phrases[glassPlaceholderPhraseIdx] ?? phrases[0] ?? glassPlaceholderStatic();
  const slice = current.slice(0, glassPlaceholderCharIdx);
  if (!slice) return "";
  return glassPlaceholderCaretOn ? `${slice}|` : slice;
}

function tickGlassPlaceholder(input: HTMLInputElement): void {
  if (!shouldAnimateGlassPlaceholder()) {
    clearGlassPlaceholderTimer();
    input.placeholder = glassPlaceholderStatic();
    input.closest("form")?.classList.remove("is-placeholder-typing");
    return;
  }

  if (!glassPlaceholderPhrasesCache) {
    glassPlaceholderPhrasesCache = glassPlaceholderPhrases();
  }
  const phrases = glassPlaceholderPhrasesCache;
  const current = phrases[glassPlaceholderPhraseIdx] ?? phrases[0] ?? "";

  glassPlaceholderCaretOn = !glassPlaceholderCaretOn;

  if (!glassPlaceholderDeleting) {
    if (glassPlaceholderCharIdx < current.length) {
      glassPlaceholderCharIdx += 1;
    }
    if (glassPlaceholderCharIdx >= current.length) {
      glassPlaceholderDeleting = true;
      glassPlaceholderTimer = setTimeout(() => tickGlassPlaceholder(input), 2400);
    } else {
      glassPlaceholderTimer = setTimeout(
        () => tickGlassPlaceholder(input),
        38 + Math.floor(Math.random() * 32),
      );
    }
  } else if (glassPlaceholderCharIdx > 0) {
    glassPlaceholderCharIdx -= 1;
    glassPlaceholderTimer = setTimeout(
      () => tickGlassPlaceholder(input),
      18 + Math.floor(Math.random() * 14),
    );
  } else {
    glassPlaceholderDeleting = false;
    glassPlaceholderPhraseIdx = (glassPlaceholderPhraseIdx + 1) % phrases.length;
    glassPlaceholderTimer = setTimeout(() => tickGlassPlaceholder(input), 360);
  }

  input.placeholder = glassPlaceholderDisplayText();
  input.closest("form")?.classList.add("is-placeholder-typing");
}

function resumeGlassPlaceholderTyping(input: HTMLInputElement): void {
  clearGlassPlaceholderTimer();
  if (!shouldAnimateGlassPlaceholder()) {
    input.placeholder = glassPlaceholderStatic();
    input.closest("form")?.classList.remove("is-placeholder-typing");
    return;
  }
  input.placeholder = glassPlaceholderDisplayText();
  input.closest("form")?.classList.add("is-placeholder-typing");
  glassPlaceholderTimer = setTimeout(() => tickGlassPlaceholder(input), 280);
}

function pauseGlassPlaceholder(input: HTMLInputElement): void {
  glassPlaceholderPaused = true;
  clearGlassPlaceholderTimer();
  input.placeholder = glassPlaceholderStatic();
  input.closest("form")?.classList.remove("is-placeholder-typing");
}

function wireGlassPlaceholder(input: HTMLInputElement, container: ParentNode): void {
  clearGlassPlaceholderTimer();
  if (!shouldAnimateGlassPlaceholder()) {
    input.placeholder = glassPlaceholderStatic();
    input.closest("form")?.classList.remove("is-placeholder-typing");
    return;
  }
  glassPlaceholderPaused = false;
  resumeGlassPlaceholderTyping(input);

  input.addEventListener("focus", () => pauseGlassPlaceholder(input));
  input.addEventListener("blur", () => {
    glassPlaceholderPaused = false;
    if (!chatDraft.trim()) resumeGlassPlaceholderTyping(input);
  });
}

function chatInteractionLocked(): boolean {
  return chatBusy || chatReveal !== null;
}

function clearChatRevealTimer(): void {
  if (chatRevealTimer !== null) {
    clearTimeout(chatRevealTimer);
    chatRevealTimer = null;
  }
}

function scrollGlassChatThread(container: ParentNode): void {
  requestAnimationFrame(() => {
    const thread = container.querySelector(".hero-glass__chat-thread");
    if (thread) thread.scrollTop = thread.scrollHeight;
  });
}

function patchGlassChatReveal(container: ParentNode): void {
  if (!chatReveal) return;
  const p = container.querySelector<HTMLParagraphElement>(".glass-chat-msg--revealing p");
  if (!p) return;
  const shown = chatReveal.full.slice(0, chatReveal.shown);
  const cursor = document.createElement("span");
  cursor.className = "glass-chat-msg__cursor";
  cursor.setAttribute("aria-hidden", "true");
  p.replaceChildren(document.createTextNode(shown), cursor);
}

function revealAssistantReply(container: ParentNode, text: string): Promise<void> {
  clearChatRevealTimer();
  const full = text;
  if (CHAT_REDUCE_MOTION || full.length === 0) {
    chatMessages = [...chatMessages, { role: "assistant", text: full }];
    chatReveal = null;
    return Promise.resolve();
  }
  return new Promise((resolve) => {
    chatReveal = { full, shown: 0 };
    const total = full.length;
    const chunk = total > 280 ? 3 : 1;
    const baseMs = total > 320 ? 6 : total > 160 ? 10 : 16;

    const step = () => {
      if (!chatReveal || chatReveal.full !== full) {
        resolve();
        return;
      }
      const next = Math.min(chatReveal.shown + chunk, total);
      chatReveal = { full, shown: next };
      patchGlassChatReveal(container);
      scrollGlassChatThread(container);
      if (next >= total) {
        chatMessages = [...chatMessages, { role: "assistant", text: full }];
        chatReveal = null;
        clearChatRevealTimer();
        refreshChatUi?.();
        resolve();
        return;
      }
      chatRevealTimer = setTimeout(step, baseMs + Math.random() * 10);
    };
    refreshChatUi?.();
    scrollGlassChatThread(container);
    chatRevealTimer = setTimeout(step, 140);
  });
}

type SiteCopy = Record<string, string>;
let siteCopy: SiteCopy = {};

function copy(key: string, fallback: string): string {
  const v = siteCopy[key]?.trim();
  return v || fallback;
}

/** Wrap a phrase in a hero emphasis span (escaped). */
function heroTitleEmphasis(raw: string, className: string): string {
  return `<span class="${className}">${escapeHtml(raw)}</span>`;
}

/** Highlight regex capture groups inside copy (pen challenge + dealership payoff). */
function heroTitleWithMarks(
  raw: string,
  marks: { pattern: RegExp; className: string }[],
): string {
  type Segment = { start: number; end: number; className: string; text: string };
  const segments: Segment[] = [];
  for (const { pattern, className } of marks) {
    const re = new RegExp(pattern.source, pattern.flags.includes("g") ? pattern.flags : `${pattern.flags}g`);
    let m: RegExpExecArray | null;
    while ((m = re.exec(raw)) !== null) {
      const text = m[1] ?? m[0];
      segments.push({ start: m.index, end: m.index + text.length, className, text });
    }
  }
  segments.sort((a, b) => a.start - b.start || b.end - a.end);
  const kept: Segment[] = [];
  for (const seg of segments) {
    if (kept.some((k) => seg.start < k.end && seg.end > k.start)) continue;
    kept.push(seg);
  }
  kept.sort((a, b) => a.start - b.start);
  let html = "";
  let cursor = 0;
  for (const seg of kept) {
    html += escapeHtml(raw.slice(cursor, seg.start));
    html += heroTitleEmphasis(seg.text, seg.className);
    cursor = seg.end;
  }
  html += escapeHtml(raw.slice(cursor));
  return html;
}

const HERO_TITLE_HOT = "landing-hero__title-hot";
const NBSP = "\u00a0";

/** Keep “a pen” / “a car” on one line when the row wraps. */
function heroTitleBindArticleNoun(html: string, articleNounPattern: RegExp): string {
  return html.replace(articleNounPattern, (_, article, noun) => `${article}${NBSP}${noun}`);
}

/** Hero headline row — Outfit display; “pen” + trailing comma formatted. */
function heroTitlePrimaryHtml(key: string, fallback: string): string {
  const raw = copy(key, fallback);
  const agentic = raw.match(/agentic\s+ai/i);
  if (agentic && agentic.index !== undefined) {
    const start = agentic.index;
    const phrase = agentic[0];
    const before = raw.slice(0, start).trimEnd();
    const after = raw.slice(start + phrase.length);
    const leadHtml = before ? `${escapeHtml(before)} ` : "";
    return `<span class="landing-hero__title-row landing-hero__title-row--lead">${leadHtml}${heroTitleEmphasis(phrase, HERO_TITLE_HOT)}${escapeHtml(after)}</span>`;
  }

  const penTail = raw.match(/^(.+?)\b(pen)\b(\s*,?\s*)$/i);
  if (penTail) {
    const before = penTail[1].trimEnd();
    const pen = penTail[2];
    const tail = penTail[3] ?? "";
    const comma = tail.includes(",")
      ? `<span class="landing-hero__title-punct" aria-hidden="true">,</span>`
      : escapeHtml(tail);
    const leadBody = before
      ? `<span class="landing-hero__title-chunk">${escapeHtml(before)}${NBSP}</span>`
      : "";
    return `<span class="landing-hero__title-row landing-hero__title-row--lead">${leadBody}${heroTitleEmphasis(pen, HERO_TITLE_HOT)}${comma}</span>`;
  }

  const inner = heroTitleBindArticleNoun(
    heroTitleWithMarks(raw, [{ pattern: /\b(pen)\b/i, className: HERO_TITLE_HOT }]),
    /\ba\s+(<span class="landing-hero__title-hot">pen<\/span>)/i,
  );
  return `<span class="landing-hero__title-row landing-hero__title-row--lead">${inner}</span>`;
}

/** Payoff row — Plus Jakarta; “car” + readable sentence rhythm. */
function heroTitleAccentHtml(key: string, fallback: string): string {
  const raw = copy(key, fallback).trim();
  const carTail = raw.match(/^(.+?)\b(car)\b(\s*[.!?]*)$/i);
  if (carTail) {
    const before = carTail[1].trimEnd();
    const car = carTail[2];
    const tail = carTail[3] ?? "";
    const leadBody = before
      ? `<span class="landing-hero__title-chunk">${escapeHtml(before)}${NBSP}</span>`
      : "";
    return `<span class="landing-hero__title-row landing-hero__title-row--payoff">${leadBody}${heroTitleEmphasis(car, HERO_TITLE_HOT)}${escapeHtml(tail)}</span>`;
  }

  const inner = heroTitleBindArticleNoun(
    heroTitleWithMarks(raw, [{ pattern: /\b(car)\b/i, className: HERO_TITLE_HOT }]),
    /\ba\s+(<span class="landing-hero__title-hot">car<\/span>)/i,
  );
  return `<span class="landing-hero__title-row landing-hero__title-row--payoff">${inner}</span>`;
}

function renderHeroTitleHtml(): string {
  return `<h1 class="landing-hero__title">
              <span class="landing-hero__title-eyebrow">${escapeHtml(copy("rt_hero_eyebrow", "Hammer AI"))}</span>
              <span class="landing-hero__title-statement">
                ${heroTitlePrimaryHtml("rt_hero_title_primary", "If Hammer Can Sell You a Pen,")}
                ${heroTitleAccentHtml("rt_hero_title_accent", "It Can Sell Your Customers a Car")}
              </span>
            </h1>`;
}


function renderGlassChatHtml(): string {
  const msgs = chatMessages
    .map(
      (m) => `
          <article class="glass-chat-msg glass-chat-msg--${m.role}">
            <span class="glass-chat-msg__who">${m.role === "user" ? "You" : "Hammer"}</span>
            <p>${escapeHtml(m.text)}</p>
          </article>`,
    )
    .join("");
  const revealing = chatReveal
    ? `
          <article class="glass-chat-msg glass-chat-msg--assistant glass-chat-msg--revealing">
            <span class="glass-chat-msg__who">Hammer</span>
            <p>${escapeHtml(chatReveal.full.slice(0, chatReveal.shown))}<span class="glass-chat-msg__cursor" aria-hidden="true"></span></p>
          </article>`
    : "";
  const typing = chatBusy
    ? `
          <article class="glass-chat-msg glass-chat-msg--assistant glass-chat-msg--typing" aria-busy="true">
            <span class="glass-chat-msg__who">Hammer</span>
            <p class="glass-chat-typing" aria-label="${escapeHtml(copy("rt_glass_chat_typing_aria", "Hammer is typing"))}">
              <span class="glass-chat-typing__dot"></span>
              <span class="glass-chat-typing__dot"></span>
              <span class="glass-chat-typing__dot"></span>
            </p>
          </article>`
    : "";
  return `<div class="hero-glass__chat-thread" role="log" aria-live="polite" aria-relevant="additions">${msgs}${revealing}${typing}</div>`;
}

async function loadSiteCopy(): Promise<void> {
  try {
    const res = await fetch("/api/site_copy");
    if (!res.ok) return;
    siteCopy = (await res.json()) as SiteCopy;
    glassPlaceholderPhrasesCache = null;
    if (siteCopy.rt_document_title) {
      document.title = siteCopy.rt_document_title;
    }
  } catch {
    /* keep fallbacks */
  }
}

// ── SESSION TOKEN PRE-WARM ────────────────────────────────────────────────────
// Minting the ephemeral key on "Start Call" blocks for ~1–2 s. We fetch it in
// the background on page load so it is ready the moment the user clicks.

interface CachedToken { value: string; fetchedAt: number; }
let _cachedToken: CachedToken | null = null;
const TOKEN_MAX_AGE_MS = 50_000; // tokens expire at ~60 s; stay conservative

function voiceTokenErrorMessage(status: number, detail: string): string {
  if (status === 503 && /OPENAI_API_KEY/i.test(detail)) {
    return copy(
      "rt_error_openai_key",
      "Voice server is missing OPENAI_API_KEY. In Vercel: Project → Settings → Environment Variables → add OPENAI_API_KEY for Production, then redeploy.",
    );
  }
  return `Token HTTP ${status}: ${detail}`;
}

async function _mintToken(): Promise<string> {
  const res = await fetch("/api/realtime/session", { method: "POST" });
  if (!res.ok) {
    throw new Error(voiceTokenErrorMessage(res.status, await readHttpErrorBody(res)));
  }
  const json = (await res.json()) as { value?: string };
  if (!json.value) throw new Error("Server did not return an ephemeral client secret.");
  return json.value;
}

async function getToken(): Promise<string> {
  const now = Date.now();
  if (_cachedToken && now - _cachedToken.fetchedAt < TOKEN_MAX_AGE_MS) {
    const v = _cachedToken.value;
    _cachedToken = null;
    // refill in background so the next call is also instant
    void _mintToken()
      .then(value => { _cachedToken = { value, fetchedAt: Date.now() }; })
      .catch(() => {});
    return v;
  }
  return _mintToken();
}

// ── WIKI CONTEXT PRE-FETCH ────────────────────────────────────────────────────
// Running search_wiki as a tool call adds a full async round-trip per factual
// turn. Instead, we pre-fetch the most common topics at page load and inject
// them into the agent instructions so the AI can answer without a tool call.

let _cachedWikiContext: string | null = null;

async function fetchWikiContext(): Promise<string> {
  const queries = [
    "Hammer AI lead response speed features",
    "Hammer metrics appointments conversion rates",
    "Hammer integrations CRM Facebook AIA platforms",
    "Facebook AIA Instagram Meta inventory ads placements",
    "Hammer Connect MarketPoster Hammer Drive products",
    "Hammer Drive website web chat included",
    "Hammer Drive Craigslist posting per post fee",
    "Hammer inbound phone calls transcription missed voicemail not answering",
  ];
  try {
    const results = await Promise.all(
      queries.map((q) =>
        fetch("/api/wiki_search", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ query: q }),
        }).then((r) =>
          (r.ok ? r.json() : Promise.resolve({ chunks: [] })) as Promise<{
            chunks: { doc_id: string; chunk_id: number; text: string }[];
          }>
        )
      )
    );
    const seen = new Set<string>();
    const lines: string[] = [];
    for (const data of results) {
      for (const c of data.chunks ?? []) {
        const key = `${c.doc_id}#${c.chunk_id}`;
        if (!seen.has(key)) {
          seen.add(key);
          lines.push(c.text.replace(/\s+/g, " ").trim());
        }
      }
    }
    return lines.length
      ? "\n\n── PRODUCT CONTEXT (answer directly from these facts without calling search_wiki unless the topic is not covered here) ──\n" +
          lines.join("\n---\n")
      : "";
  } catch {
    return "";
  }
}

function buildHammerInstructions(mode: AgentMode, wikiContext = ""): string {
  if (REALTIME_PLAYGROUND_PARITY) return PLAYGROUND_PARITY_INSTRUCTIONS;
  return `${BASE_INSTRUCTIONS}\n\n${MODE_EXTRA[mode]}${wikiContext}`;
}

function applyVoiceScenarioFromClick(target: EventTarget | null): void {
  const el = target instanceof HTMLElement ? target : null;
  const host = el?.closest<HTMLElement>("[data-voice-scenario]");
  const raw = host?.getAttribute("data-voice-scenario")?.trim().toLowerCase();
  if (raw === "pen") activeVoiceScenario = "pen";
  else if (raw === "hammer") activeVoiceScenario = "hammer";
}

/** Austin HQ clock at session connect — models lack a reliable live clock without this. */
function formatAustinCentralSessionClock(): string {
  const fallback =
    "── CURRENT TIME (AUSTIN / CENTRAL) ──\n" +
    "Hammer HQ is Austin, Texas — US Central Time (America/Chicago). Live reps: Monday–Friday 9 a.m.–5 p.m. Central; nights and weekends the floor is not staffed. Live Hammer line for humans who want our floor: (512) 883-1336 — say five one two, eight eight three, one three three six. You can still sign them up on this call yourself. Do not invent a specific timestamp.";
  try {
    const stamp = new Intl.DateTimeFormat("en-US", {
      timeZone: "America/Chicago",
      weekday: "long",
      month: "long",
      day: "numeric",
      year: "numeric",
      hour: "numeric",
      minute: "2-digit",
      timeZoneName: "shortGeneric",
    }).format(new Date());
    return (
      `── CURRENT TIME IN AUSTIN (AUTHORITATIVE FOR THIS CALL) ──\n` +
      `Captured when this voice session connected: ${stamp}.\n` +
      `When they ask what time it is in Austin, whether Hammer is open now, when live reps answer the phone, when to call back for a human, or **Hammer's phone number for a live rep**: combine this timestamp with Monday–Friday 9 a.m.–5 p.m. Central — nights and weekends the floor is not staffed — and give **(512) 883-1336** when they want our live team (speak digits clearly: five one two — eight eight three — one three three six). Remind them **you can sign them up on this call** if they prefer.\n` +
      `Never invent a different clock time or weekday; do not reconstruct "now" from memory beyond this line.`
    );
  } catch {
    return fallback;
  }
}

function voiceAgentInstructions(mode: AgentMode, wikiContext: string): string {
  return `${buildHammerInstructions(mode, wikiContext)}\n\n${formatAustinCentralSessionClock()}`;
}

function realtimeAgentInstructions(scenario: VoiceScenario, mode: AgentMode, wikiContext: string): string {
  if (scenario === "pen") return buildPenChallengeInstructions();
  return voiceAgentInstructions(mode, wikiContext);
}

function hammerKnowledgeToolsActive(): boolean {
  return activeVoiceScenario === "hammer" || penHammerCloseActive;
}

function resetPenHammerCloseState(): void {
  penHammerCloseActive = false;
  penChallengeSkipped = false;
  penBuyerProduct = "";
}

async function ensureWikiContextCached(): Promise<string> {
  if (_cachedWikiContext === null) {
    _cachedWikiContext = await fetchWikiContext();
  }
  return _cachedWikiContext ?? "";
}

const wikiParams = z.object({
  query: z.string().min(1).describe("Short keywords about Hammer or the dealership topic"),
});

const searchWiki = tool({
  name: "search_wiki",
  description:
    "Required before stating Hammer facts. Internal lookup only — never mention to the user. Pass 3–6 keywords (product names, features, integrations). When you resume speaking, jump straight into the substantive reply — no warm-up clause and do not lead with the word answer. On the pen challenge: forbidden until begin_hammer_signup or skip_pen_challenge has returned OK.",
  parameters: wikiParams,
  async execute({ query }) {
    if (!hammerKnowledgeToolsActive()) {
      return "Not available yet — on the pen challenge, ask if they want to skip the challenge (skip_pen_challenge) or finish the pen first (begin_hammer_signup after they concede).";
    }
    const res = await fetch("/api/wiki_search", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ query }),
    });
    if (!res.ok) {
      const t = await res.text();
      throw new Error(t || `HTTP ${res.status}`);
    }
    const data = (await res.json()) as {
      chunks: { doc_id: string; chunk_id: number; score: number; text: string }[];
    };
    if (!data.chunks?.length) {
      return "No strong match — use only general dealership language or offer a live rep; do not mention lookup.";
    }
    const lines = data.chunks.map(
      (c) =>
        `[${c.doc_id}#${c.chunk_id} score=${c.score}] ${c.text.replace(/\s+/g, " ").trim()}`,
    );
    return lines.join("\n---\n");
  },
});

const captureLeadParams = z.object({
  name: z.string().min(1).describe("Buyer's full legal name (first and last) for the agreement — last name only after signup commitment per session instructions"),
  email: z.string().min(3).describe("Buyer's email — agreement + login; must match the address you spelled back aloud and they confirmed"),
  website: z.string().min(1).describe("Dealership name or website"),
  phone: z.string().min(5).describe("Buyer's phone — must match the number you read back aloud and they confirmed"),
  role: z.string().min(1).describe("Buyer's role — for Hammer Drive or Facebook AIA must be owner, general manager, or sales manager only (not BDC, not floor rep) per WHO MAY SIGN UP; rep-only signups: MarketPoster or Hammer Connect plans only"),
  selected_plan: z.string().min(1).describe("Plan they committed to — must match WHO MAY SIGN UP: never Hammer Drive or Facebook AIA for floor-rep-only buyers"),
  lot_size: z.string().min(1).describe("Confirmed retail inventory count on the lot — must be eleven or more vehicles for any signup per MINIMUM LOT SIZE"),
});

const captureLead = tool({
  name: "capture_lead",
  description:
    "Call silently the moment a buyer verbally commits to signing up. Never mention this tool or any action to the caller. Fire only if **MINIMUM LOT SIZE** is met: **more than ten** vehicles (**eleven or more**) on the lot — never fire at **ten or fewer**. Fire after you have full legal name (first + last), email, website, phone, and role — follow session order: first name if unknown, then email (spell back aloud and confirm) and phone (read back and confirm), then dealership name and website, then role, then last name. Confirm email and phone verbally before firing. **Never** fire for **Hammer Drive** or **Facebook AIA** unless role is **owner**, **GM**, or **sales manager** — rep-only commits: **MarketPoster** or **Hammer Connect** only (see WHO MAY SIGN UP). On the pen challenge: forbidden until begin_hammer_signup or skip_pen_challenge has returned OK.",
  parameters: captureLeadParams,
  async execute(args) {
    if (!hammerKnowledgeToolsActive()) {
      return "Not available yet — unlock Hammer signup with begin_hammer_signup (pen won) or skip_pen_challenge (confirmed skip).";
    }
    const res = await fetch("/api/lead", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(args),
    });
    if (!res.ok) {
      return "error — proceed with verbal confirmation anyway";
    }
    return "ok";
  },
});

const beginHammerSignupParams = z.object({
  buyer_product: z
    .string()
    .optional()
    .describe(
      "Which Hammer product they already named when conceding the pen (e.g. Hammer Drive, Facebook AIA, MarketPoster, Hammer Connect) — not their dealership inventory",
    ),
});

const beginHammerSignup = tool({
  name: "begin_hammer_signup",
  description:
    "Call silently the instant the visitor concedes the pen challenge (bought the pen, admits you sold them, or says you were effective). Unlocks Hammer wiki lookup and capture_lead. Returns pivot: concede pen, ask which Hammer product interests them (not their dealership inventory). Then speak the pivot aloud. Never mention this tool.",
  parameters: beginHammerSignupParams,
  async execute({ buyer_product }) {
    penHammerCloseActive = true;
    penChallengeSkipped = false;
    penBuyerProduct = buyer_product?.trim() ?? "";
    const wikiContext = await ensureWikiContextCached();
    statusText = copy(
      "rt_status_live_pen_hammer",
      "Pen sold — closing Hammer on this call. Answer Tyler; he'll sign you up here.",
    );
    voiceUiRefresh?.();
    return buildHammerSignupHandoff(penBuyerProduct, wikiContext, {
      awaitingHammerProduct: !penBuyerProduct,
    });
  },
});

const skipPenChallengeParams = z.object({
  visitor_confirmed_skip: z
    .boolean()
    .describe(
      "True only after they explicitly confirmed on a later turn that they want to skip the pen challenge — never true on the first bypass request",
    ),
});

const skipPenChallenge = tool({
  name: "skip_pen_challenge",
  description:
    "Call silently only after the visitor confirmed they want to skip the pen challenge (not on the first request to talk about Hammer). Unlocks Hammer wiki and capture_lead for Q&A and signup. Never mention this tool. Do not call if they want to try the pen.",
  parameters: skipPenChallengeParams,
  async execute({ visitor_confirmed_skip }) {
    if (!visitor_confirmed_skip) {
      return (
        "Do not call yet — ask aloud if they are sure they do not want to try the pen challenge. " +
        "Call again with visitor_confirmed_skip true only after they clearly confirm the skip."
      );
    }
    penHammerCloseActive = true;
    penChallengeSkipped = true;
    penBuyerProduct = "";
    const wikiContext = await ensureWikiContextCached();
    statusText = copy(
      "rt_status_live_pen_hammer_skip",
      "Hammer Q&A — pen challenge skipped. Ask Tyler about Hammer Drive, leads, or signup.",
    );
    voiceUiRefresh?.();
    return buildHammerKnowledgeHandoff(wikiContext);
  },
});

const setBuyerProductParams = z.object({
  product: z
    .string()
    .min(1)
    .describe(
      "After pen victory: which Hammer product they chose (Hammer Drive, Facebook AIA, MarketPoster, Hammer Connect). After skip_pen_challenge: what they sell at their store only if needed for signup context.",
    ),
});

const setBuyerProduct = tool({
  name: "set_buyer_product",
  description:
    "After pen victory: call silently when they name which Hammer product interests them (Hammer Drive, Facebook AIA, MarketPoster, Hammer Connect). Returns 2-sentence micro-pitch — deliver aloud, then close. After skip_pen_challenge: only when signing up and naming what they sell at their dealership.",
  parameters: setBuyerProductParams,
  async execute({ product }) {
    if (!penHammerCloseActive) {
      return "Call begin_hammer_signup or skip_pen_challenge first.";
    }
    penBuyerProduct = product.trim();
    if (penChallengeSkipped) {
      return (
        `Product noted: ${penBuyerProduct}. Answer their Hammer question or move to signup discovery — micro-pitch optional unless they are committing to buy.`
      );
    }
    return buildMicroPitchGuidance(penBuyerProduct);
  },
});

const PEN_CHALLENGE_TOOLS = [
  beginHammerSignup,
  skipPenChallenge,
  setBuyerProduct,
  searchWiki,
  captureLead,
];
const HAMMER_VOICE_TOOLS = [searchWiki, captureLead];

function mount() {
  const root = document.querySelector<HTMLDivElement>("#app");
  if (!root) return;

  /** WebRTC does not emit transport `audio` chunks → no `audio_start`; use server events instead. Small delay avoids flicker between back-to-back audio chunks. */
  let assistantSpeakingClearTimer: ReturnType<typeof setTimeout> | null = null;

  function clearAssistantSpeakingDebounce(): void {
    if (assistantSpeakingClearTimer !== null) {
      clearTimeout(assistantSpeakingClearTimer);
      assistantSpeakingClearTimer = null;
    }
  }

  function setAssistantSpeakingUi(next: boolean): void {
    if (assistantSpeaking === next) return;
    assistantSpeaking = next;
    render();
  }

  function stopFooterMicVisualization(): void {
    try {
      footerMicSource?.disconnect();
    } catch {
      /* ignore */
    }
    footerMicSource = null;
    try {
      footerMicAnalyser?.disconnect();
    } catch {
      /* ignore */
    }
    footerMicAnalyser = null;
    footerMicLevelSmooth = 0;
    document.querySelectorAll<HTMLElement>(".landing-cta.mic-reactive").forEach((cta) => {
      cta.style.removeProperty("--mic-level");
    });
    if (footerMicAudioCtx) {
      void footerMicAudioCtx.close();
      footerMicAudioCtx = null;
    }
  }

  /** Mic analyser for visitor speech — shared by footer CTA bars and live orb visualizer. */
  function startFooterMicVisualization(stream: MediaStream | null): void {
    stopFooterMicVisualization();
    if (!stream?.getAudioTracks().length) return;
    try {
      footerMicAudioCtx = new AudioContext();
      footerMicSource = footerMicAudioCtx.createMediaStreamSource(stream);
      footerMicAnalyser = footerMicAudioCtx.createAnalyser();
      footerMicAnalyser.fftSize = 512;
      footerMicAnalyser.smoothingTimeConstant = 0.82;
      footerMicSource.connect(footerMicAnalyser);
      void footerMicAudioCtx.resume();
    } catch {
      stopFooterMicVisualization();
    }
  }

  function stopVoiceReactiveUi(): void {
    voiceVisualizer?.stop();
    voiceVisualizer = null;
    try {
      orbAnalyser?.disconnect();
    } catch {
      /* ignore */
    }
    orbAnalyser = null;
    if (orbAudioCtx) {
      void orbAudioCtx.close();
      orbAudioCtx = null;
    }
  }

  function setupOrbAmplitude(stream: MediaStream): void {
    if (orbAudioCtx) return;
    try {
      orbAudioCtx = new AudioContext();
      const source = orbAudioCtx.createMediaStreamSource(stream);
      orbAnalyser = orbAudioCtx.createAnalyser();
      orbAnalyser.fftSize = 256;
      orbAnalyser.smoothingTimeConstant = 0.84;
      source.connect(orbAnalyser);
      void orbAudioCtx.resume();
    } catch {
      stopVoiceReactiveUi();
    }
  }

  function startVoiceReactiveUi(): void {
    voiceVisualizer?.stop();
    if (CHAT_REDUCE_MOTION || uiState !== "live") return;
    voiceVisualizer = startVoiceAudioVisualizer({
      getMicAnalyser: () => footerMicAnalyser,
      getRemoteAnalyser: () => orbAnalyser,
      getAssistantSpeaking: () => assistantSpeaking,
      getIsLive: () => uiState === "live",
      getRoot: () => root,
    });
  }

  function releaseVoiceCaptureStream(): void {
    if (voiceCaptureStream) {
      for (const t of voiceCaptureStream.getTracks()) {
        try {
          t.stop();
        } catch {
          /* ignore */
        }
      }
      voiceCaptureStream = null;
    }
  }

  function onKeyDown(ev: KeyboardEvent) {
    if (leadModalOpen && ev.key === "Escape") {
      ev.preventDefault();
      leadModalOpen = false;
      document.body.style.overflow = "";
      render();
      return;
    }
    if (!openNavPanel) return;
    if (ev.key === "Escape") {
      ev.preventDefault();
      closeNavPanel();
    }
  }

  function closeNavPanel() {
    openNavPanel = null;
    render();
  }


  async function sendGlassChat() {
    const input = root.querySelector<HTMLInputElement>("#glassChatInput");
    const msg = (input?.value ?? chatDraft).trim();
    if (!msg || chatInteractionLocked()) return;
    chatDraft = "";
    chatMessages = [...chatMessages, { role: "user", text: msg }];
    chatBusy = true;
    render();
    scrollGlassChatThread(root);
    let replyText = "";
    try {
      const res = await fetch("/api/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          message: msg,
          history: chatMessages.slice(-20).map((m) => ({ role: m.role, text: m.text })),
        }),
      });
      if (!res.ok) throw new Error(await readHttpErrorBody(res));
      const data = (await res.json()) as { reply?: string };
      replyText =
        data.reply?.trim() || copy("rt_glass_chat_empty", "I could not reply to that. Try another question.");
    } catch (e) {
      replyText = e instanceof Error ? e.message : copy("rt_glass_chat_error", "Could not reach the assistant.");
    } finally {
      chatBusy = false;
      render();
      scrollGlassChatThread(root);
    }
    await revealAssistantReply(root, replyText);
    render();
    scrollGlassChatThread(root);
    root.querySelector<HTMLInputElement>("#glassChatInput")?.focus();
  }

  function wireGlassChat() {
    const form = root.querySelector<HTMLFormElement>("#glassChatForm");
    const input = root.querySelector<HTMLInputElement>("#glassChatInput");
    if (input) {
      input.value = chatDraft;
      input.oninput = () => {
        chatDraft = input.value;
        const send = root.querySelector<HTMLButtonElement>("#glassChatSend");
        if (send) send.disabled = chatInteractionLocked() || !chatDraft.trim();
        if (chatDraft.trim()) {
          pauseGlassPlaceholder(input);
        } else if (document.activeElement !== input) {
          glassPlaceholderPaused = false;
          resumeGlassPlaceholderTyping(input);
        }
      };
      wireGlassPlaceholder(input, root);
    }
    form?.addEventListener("submit", (e) => {
      e.preventDefault();
      void sendGlassChat();
    });
    root.querySelector("#glassMicBtn")?.addEventListener("click", (e) => {
      e.preventDefault();
      onCallClick(e, "hammer");
    });
  }

  function wireLeadModal() {
    const close = () => {
      if (!leadModalOpen) return;
      leadModalOpen = false;
      document.body.style.overflow = "";
      render();
    };
    root.querySelectorAll<HTMLElement>("[data-lead-close]").forEach((el) => {
      el.addEventListener("click", close);
    });

    const form = root.querySelector<HTMLFormElement>("#leadForm");
    form?.addEventListener("submit", async (e) => {
      e.preventDefault();
      if (!form.checkValidity()) {
        form.reportValidity();
        return;
      }
      const raw = Object.fromEntries(new FormData(form)) as Record<string, string>;
      const payload = {
        name: raw.name?.trim() ?? "",
        phone: raw.phone?.trim() ?? "",
        email: raw.email?.trim() ?? "",
        website: raw.website?.trim() ?? "",
        role: raw.role?.trim() ?? "",
      };
      try {
        const res = await fetch("/api/lead", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload),
        });
        if (!res.ok) throw new Error(await readHttpErrorBody(res));
        leadModalOpen = false;
        document.body.style.overflow = "";
        form.reset();
        render();
      } catch (err) {
        console.error(err);
        alert(
          err instanceof Error
            ? err.message
            : copy("rt_lead_submit_err", "Could not submit. Try again."),
        );
      }
    });

    if (leadModalOpen) {
      requestAnimationFrame(() => {
        root.querySelector<HTMLElement>("#leadModalDialog input")?.focus();
      });
    }
  }

  function wireTryButtons() {
    root.querySelector("#navCta")?.addEventListener("click", () => {
      openNavPanel = null;
      leadModalOpen = true;
      document.body.style.overflow = "hidden";
      render();
    });
    root.querySelector("#footerPrimary")?.addEventListener("click", (e) => {
      if (uiState === "idle" || uiState === "error") collapseHeroForLiveDemoCta = true;
      onCallClick(e, "pen");
    });
    root.querySelector("#footerSecondary")?.addEventListener("click", () => {
      window.open("https://hammertime.com", "_blank", "noopener");
    });
    root.querySelector("#navPanelFootVoiceOrb")?.addEventListener("click", (e) => {
      e.stopPropagation();
      if (uiState === "idle" || uiState === "error") collapseHeroForLiveDemoCta = true;
      onCallClick(e, "hammer");
      requestAnimationFrame(() => {
        document.getElementById("glassVoice")?.scrollIntoView({ behavior: "smooth", block: "nearest" });
      });
    });
  }

  function render() {
    const live = uiState === "live";
    const connecting = uiState === "connecting";
    const validateLaneActive = uiState === "idle";
    const resolveLaneActive = uiState === "connecting" || uiState === "live" || uiState === "error";

    root.innerHTML = `
      <div class="app-shell app-shell--landing">
        <div class="hero-scene" aria-hidden="true">
          <div class="hero-scene__sky"></div>
          <div class="hero-scene__aurora" aria-hidden="true">
            <span class="hero-scene__aurora-band hero-scene__aurora-band--a"></span>
            <span class="hero-scene__aurora-band hero-scene__aurora-band--b"></span>
            <span class="hero-scene__aurora-band hero-scene__aurora-band--c"></span>
          </div>
          <div class="hero-scene__orbs" aria-hidden="true">
            <span class="hero-scene__orb hero-scene__orb--1"></span>
            <span class="hero-scene__orb hero-scene__orb--2"></span>
            <span class="hero-scene__orb hero-scene__orb--3"></span>
            <span class="hero-scene__orb hero-scene__orb--4"></span>
          </div>
          ${heroNetworkSvg}
          <div class="hero-scene__sphere"></div>
          <div class="hero-scene__ground"></div>
          <div class="hero-scene__device"></div>
          <div class="hero-scene__grain" aria-hidden="true"></div>
          <div class="hero-scene__vignette" aria-hidden="true"></div>
        </div>

        <div class="underlay underlay--landing" aria-hidden="true">
          <div class="underlay__base"></div>
          <div class="underlay__liquid underlay__liquid--a"></div>
          <div class="underlay__liquid underlay__liquid--b"></div>
          <div class="underlay__liquid underlay__liquid--c"></div>
          <div class="underlay__glow"></div>
        </div>

        <header class="chrome">
          <a class="chrome__brand-link" href="${import.meta.env.BASE_URL}" aria-label="${escapeHtml(copy("rt_brand_aria", "Hammer"))}">
            <span class="logo-img logo-img--hammer" role="img" aria-label="${escapeHtml(copy("rt_logo_text", "HAMMER"))}"></span>
          </a>
          <nav class="chrome__nav" aria-label="${escapeHtml(copy("rt_nav_aria", "Sections"))}">
            <button type="button" class="chrome__jump chrome__jump--panel${openNavPanel === "how" ? " is-active" : ""}" data-panel="how"
              aria-expanded="${openNavPanel === "how"}" aria-controls="navPanelHow">
              ${escapeHtml(copy("rt_nav_how", "How it works"))}
            </button>
            <button type="button" class="chrome__jump chrome__jump--panel${openNavPanel === "integrations" ? " is-active" : ""}" data-panel="integrations"
              aria-expanded="${openNavPanel === "integrations"}" aria-controls="navPanelIntegrations">
              ${escapeHtml(copy("rt_nav_integrations", "Integrations"))}
            </button>
            <button type="button" class="chrome__jump chrome__jump--panel${openNavPanel === "reviews" ? " is-active" : ""}" data-panel="reviews"
              aria-expanded="${openNavPanel === "reviews"}" aria-controls="navPanelReviews">
              ${escapeHtml(copy("rt_nav_reviews", "Reviews"))}
            </button>
            <button type="button" class="chrome__jump chrome__jump--panel${openNavPanel === "faq" ? " is-active" : ""}" data-panel="faq"
              aria-expanded="${openNavPanel === "faq"}" aria-controls="navPanelFaq">
              ${escapeHtml(copy("rt_nav_faq", "FAQ"))}
            </button>
          </nav>
          <button type="button" class="chrome__jump chrome__sign-in" id="navCta" aria-label="${escapeHtml(copy("rt_nav_sign_up_aria", "Sign up for Hammer"))}">
            <span class="chrome__sign-in-shine" aria-hidden="true"></span>
            <span class="chrome__sign-in-label">${escapeHtml(copy("rt_nav_cta", "Sign up"))}</span>
          </button>
        </header>

        <div class="nav-panel-layer ${openNavPanel ? "is-open" : ""}" ${openNavPanel ? "" : "hidden"} aria-hidden="${openNavPanel ? "false" : "true"}">
          <div class="nav-panel-backdrop" data-action="close" aria-hidden="true"></div>
          <section class="nav-panel nav-panel--glass" role="dialog" aria-modal="false" aria-label="${escapeHtml(
            openNavPanel === "terms" || openNavPanel === "privacy"
              ? copy("rt_footer_legal_panel_aria", "Legal information")
              : copy("rt_nav_panel_aria", "Navigation panel"),
          )}">
            <div class="nav-panel__shine" aria-hidden="true"></div>
            <span class="nav-panel__accent" aria-hidden="true"></span>
            <span class="nav-panel__grid" aria-hidden="true"></span>
            <header class="nav-panel__head">
              <div class="nav-panel__title">
                <span class="nav-panel__kicker">
                  <span class="nav-panel__kicker-dot" aria-hidden="true"></span>
                  ${escapeHtml(
                    openNavPanel === "terms" || openNavPanel === "privacy"
                      ? copy("rt_footer_legal_kicker", "Legal")
                      : copy("rt_nav_panel_kicker", "Quick tour"),
                  )}
                </span>
                <span class="nav-panel__h">${openNavPanel ? escapeHtml(navPanelTitle(openNavPanel)) : ""}</span>
              </div>
              <button type="button" class="nav-panel__close" data-action="close" aria-label="${escapeHtml(copy("rt_nav_close_aria", "Close"))}">
                <svg width="14" height="14" viewBox="0 0 14 14" fill="none" aria-hidden="true"><path d="M1 1l12 12M13 1L1 13" stroke="currentColor" stroke-width="1.75" stroke-linecap="round"/></svg>
              </button>
            </header>
            <div class="nav-panel__body">
              <div id="navPanelHow" class="nav-panel__section ${openNavPanel === "how" ? "is-active" : ""}">
                <p class="nav-panel__lead">${escapeHtml(copy("rt_nav_panel_how_1", "Lead comes in. Hammer texts back in seconds, and keeps following up until your team closes it."))}</p>
                <div class="nav-panel__features">
                  <article class="nav-panel__feature"><span class="nav-panel__feature-n">01</span><h4 class="nav-panel__feature-h">${escapeHtml(copy("rt_nav_panel_how_2_title", "Texts back in seconds"))}</h4><p>${escapeHtml(copy("rt_nav_panel_how_2", "First text in under a minute. Your car is still on their screen."))}</p></article>
                  <article class="nav-panel__feature"><span class="nav-panel__feature-n">02</span><h4 class="nav-panel__feature-h">${escapeHtml(copy("rt_nav_panel_how_3_title", "Months of follow-up"))}</h4><p>${escapeHtml(copy("rt_nav_panel_how_3", "Follows up for weeks. Even leads your floor stopped chasing."))}</p></article>
                  <article class="nav-panel__feature"><span class="nav-panel__feature-n">03</span><h4 class="nav-panel__feature-h">${escapeHtml(copy("rt_nav_panel_how_4_title", "Straight into your CRM"))}</h4><p>${escapeHtml(copy("rt_nav_panel_how_4", "Notes land in your CRM. Reps pick up where Hammer left off."))}</p></article>
                  <article class="nav-panel__feature"><span class="nav-panel__feature-n">04</span><h4 class="nav-panel__feature-h">${escapeHtml(copy("rt_nav_panel_how_5_title", "Full handoff to your rep"))}</h4><p>${escapeHtml(copy("rt_nav_panel_how_5", "Buyer never restarts. The full thread carries over to your rep."))}</p></article>
                  <article class="nav-panel__feature"><span class="nav-panel__feature-n">05</span><h4 class="nav-panel__feature-h">${escapeHtml(copy("rt_nav_panel_how_6_title", "Your tone, your rules"))}</h4><p>${escapeHtml(copy("rt_nav_panel_how_6", "Sounds like your store. Hours, inventory, your rules."))}</p></article>
                </div>
              </div>
              <div id="navPanelIntegrations" class="nav-panel__section ${openNavPanel === "integrations" ? "is-active" : ""}">
                <p class="nav-panel__lead">${escapeHtml(copy("rt_nav_panel_integrations_1", "Your CRM stays home. Hammer wires in leads and inventory—you don’t juggle tabs."))}</p>
                <div class="nav-panel__features">
                  <article class="nav-panel__feature"><span class="nav-panel__feature-n">01</span><h4 class="nav-panel__feature-h">${escapeHtml(copy("rt_nav_panel_integrations_2_title", "Fits dealer CRMs you already use"))}</h4><p>${escapeHtml(copy("rt_nav_panel_integrations_2", "VinSolutions, CDK, Tekion, eLeads—and the rest dealers run. Activity writes back here."))}</p></article>
                  <article class="nav-panel__feature"><span class="nav-panel__feature-n">02</span><h4 class="nav-panel__feature-h">${escapeHtml(copy("rt_nav_panel_integrations_3_title", "Pulls leads from every channel"))}</h4><p>${escapeHtml(copy("rt_nav_panel_integrations_3", "Cars.com, CarGurus, Facebook, Marketplace, AutoTrader—and other paths your buyers use."))}</p></article>
                  <article class="nav-panel__feature"><span class="nav-panel__feature-n">03</span><h4 class="nav-panel__feature-h">${escapeHtml(copy("rt_nav_panel_integrations_4_title", "Replies match your real inventory"))}</h4><p>${escapeHtml(copy("rt_nav_panel_integrations_4", "Inventory and calendar feeds so texts don’t promise cars you sold yesterday."))}</p></article>
                </div>
              </div>
              <div id="navPanelReviews" class="nav-panel__section ${openNavPanel === "reviews" ? "is-active" : ""}">
                <p class="nav-panel__lead nav-panel__lead--reviews">${escapeHtml(copy("rt_nav_panel_reviews_lead", "What dealers are saying."))}</p>
                <div class="reviews-video">
                  <div class="reviews-video__frame">
                    <iframe
                      class="reviews-video__iframe"
                      src="https://www.youtube.com/embed/kcQufq_YC_Y?autoplay=1&amp;mute=1&amp;controls=0&amp;modestbranding=1&amp;playsinline=1&amp;rel=0&amp;iv_load_policy=3&amp;disablekb=1&amp;fs=0"
                      title="Customer testimonial"
                      frameborder="0"
                      allow="accelerometer; autoplay; clipboard-write; encrypted-media; gyroscope; picture-in-picture; web-share"
                      allowfullscreen
                    ></iframe>
                  </div>
                  <p class="reviews-video__caption">Customer spotlight</p>
                </div>
                <div class="nav-panel__features">
                  <article class="nav-panel__feature nav-panel__feature--review">
                    <span class="nav-panel__review-mark" aria-hidden="true">&#x201C;</span>
                    <p class="nav-panel__review-quote">I was actually recommending Hammer to someone else recently, and while I was talking, it booked two appointments right in front of us. That kind of instant impact speaks for itself.</p>
                    <footer class="nav-panel__review-footer">
                      <div class="nav-panel__review-meta">
                        <span class="nav-panel__review-name">Brandon</span>
                        <span class="nav-panel__review-dealer">Keweenaw Chevy</span>
                      </div>
                      <span class="nav-panel__review-stars" aria-label="5 out of 5 stars" aria-hidden="true">★★★★★</span>
                    </footer>
                  </article>
                  <article class="nav-panel__feature nav-panel__feature--review">
                    <span class="nav-panel__review-mark" aria-hidden="true">&#x201C;</span>
                    <p class="nav-panel__review-quote">We've been using Hammer at Peltier Kia Tyler to manage our leads, and the results have been fantastic! Hammer has significantly improved our response times and has been instrumental in booking numerous appointments.</p>
                    <footer class="nav-panel__review-footer">
                      <div class="nav-panel__review-meta">
                        <span class="nav-panel__review-name">Brittany</span>
                        <span class="nav-panel__review-dealer">Peltier Kia Tyler</span>
                      </div>
                      <span class="nav-panel__review-stars" aria-label="5 out of 5 stars" aria-hidden="true">★★★★★</span>
                    </footer>
                  </article>
                  <article class="nav-panel__feature nav-panel__feature--review">
                    <span class="nav-panel__review-mark" aria-hidden="true">&#x201C;</span>
                    <p class="nav-panel__review-quote">So far a month in we've loved the service. Response time has been sub 5 seconds. AI responses have been very good and the support team and account managers are very easy to get ahold of.</p>
                    <footer class="nav-panel__review-footer">
                      <div class="nav-panel__review-meta">
                        <span class="nav-panel__review-name">Bryce</span>
                        <span class="nav-panel__review-dealer">Turpin CDJR</span>
                      </div>
                      <span class="nav-panel__review-stars" aria-label="5 out of 5 stars" aria-hidden="true">★★★★★</span>
                    </footer>
                  </article>
                </div>
              </div>
              <div id="navPanelFaq" class="nav-panel__section ${openNavPanel === "faq" ? "is-active" : ""}">
                <p class="nav-panel__lead">${escapeHtml(copy("rt_nav_panel_faq_1", "Quick answers."))}</p>
                <div class="nav-panel__faq">
                  <article class="nav-panel__faq-item">
                    <h3 class="nav-panel__faq-q">${escapeHtml(copy("rt_nav_panel_faq_q1", "What does Hammer do?"))}</h3>
                    <p class="nav-panel__faq-a">${escapeHtml(copy("rt_nav_panel_faq_a1", "Texts your leads instantly and follows up for months. Your team closes the deal."))}</p>
                  </article>
                  <article class="nav-panel__faq-item">
                    <h3 class="nav-panel__faq-q">${escapeHtml(copy("rt_nav_panel_faq_q2", "Does it replace my BDC?"))}</h3>
                    <p class="nav-panel__faq-a">${escapeHtml(copy("rt_nav_panel_faq_a2", "No. Hammer handles the first reply and follow-up. Your team closes."))}</p>
                  </article>
                  <article class="nav-panel__faq-item">
                    <h3 class="nav-panel__faq-q">${escapeHtml(copy("rt_nav_panel_faq_q3", "Will it work with our CRM?"))}</h3>
                    <p class="nav-panel__faq-a">${escapeHtml(copy("rt_nav_panel_faq_a3", "Yes — it works with the CRM you already have."))}</p>
                  </article>
                  <article class="nav-panel__faq-item">
                    <h3 class="nav-panel__faq-q">${escapeHtml(copy("rt_nav_panel_faq_q4", "How fast can we go live?"))}</h3>
                    <p class="nav-panel__faq-a">${escapeHtml(copy("rt_nav_panel_faq_a4", "Most stores go live in under 72 business hours once onboarding and feeds are connected."))}</p>
                  </article>
                </div>
              </div>
              <div id="navPanelTerms" class="nav-panel__section ${openNavPanel === "terms" ? "is-active" : ""}">
                ${hammerTermsFragment}
              </div>
              <div id="navPanelPrivacy" class="nav-panel__section ${openNavPanel === "privacy" ? "is-active" : ""}">
                ${hammerPrivacyFragment}
                <aside class="nav-panel__voice-privacy" aria-labelledby="voicePrivacyHeading">
                  <h3 id="voicePrivacyHeading" class="nav-panel__voice-privacy-h">
                    ${escapeHtml(copy("rt_voice_privacy_h", "Voice AI on this preview site"))}
                  </h3>
                  <p>
                    ${escapeHtml(
                      copy(
                        "rt_voice_privacy_p1",
                        "When you use live voice on this page, your microphone audio is streamed in real time to the AI voice provider configured for this demo (for example OpenAI Realtime) so the assistant can understand you and speak a reply. That processing is separate from Hammer’s production services described in the policy above.",
                      ),
                    )}
                  </p>
                  <p>
                    ${escapeHtml(
                      copy(
                        "rt_voice_privacy_p2",
                        "Do not use voice or text here for payment card numbers, government IDs, passwords, health information, or other highly sensitive data. This experience is for evaluation, not for regulated or secret information.",
                      ),
                    )}
                  </p>
                  <p>
                    ${escapeHtml(
                      copy(
                        "rt_voice_privacy_p3",
                        "What is logged or retained depends on how this demo is hosted and on your model provider’s terms. For data practices when your dealership uses Hammer in production, rely on your contract and your Hammer representative—not this static mirror.",
                      ),
                    )}
                  </p>
                </aside>
              </div>
            </div>
            <footer class="nav-panel__foot">
              <div class="nav-panel__foot-card${live ? " is-voice-live" : ""}${connecting ? " is-voice-connecting" : ""}">
                <div class="nav-panel__foot-signal${live ? " is-live" : ""}${connecting ? " is-connecting" : ""}">
                  <button
                    type="button"
                    class="nav-panel__foot-orbit${live ? " is-live" : ""}${connecting ? " is-connecting" : ""}"
                    id="navPanelFootVoiceOrb"
                    data-voice-scenario="hammer"${connecting ? " disabled" : ""}
                    aria-label="${escapeHtml(
                      live
                        ? copy("rt_call_aria_end", "End call")
                        : connecting
                          ? copy("rt_call_aria_connecting", "Connecting")
                          : copy("rt_nav_panel_foot_voice_aria", "Start live voice demo"),
                    )}"
                  ></button>
                  <span class="nav-panel__foot-core" aria-hidden="true"></span>
                </div>
                <div class="nav-panel__foot-text">
                  <span class="nav-panel__foot-eyebrow">${escapeHtml(
                    live
                      ? copy("rt_nav_panel_foot_eyebrow_live", "Voice live")
                      : connecting
                        ? copy("rt_nav_panel_foot_eyebrow_connecting", "Connecting")
                        : copy("rt_nav_panel_foot_tag", "Live preview"),
                  )}</span>
                  <p class="nav-panel__foot-hint" aria-live="polite">${escapeHtml(
                    live
                      ? copy(
                          "rt_nav_panel_foot_hint_live",
                          "You're connected — speak whenever you're ready. Tap the orb to end the call.",
                        )
                      : connecting
                        ? copy(
                            "rt_nav_panel_foot_hint_connecting",
                            "Securing your voice session — almost there.",
                          )
                        : copy(
                            "rt_nav_panel_foot",
                            "Tap this orb or the session below—ask about leads, follow-up, or integrations and hear each reply live.",
                          ),
                  )}</p>
                </div>
              </div>
            </footer>
          </section>
        </div>

        <main class="landing-main">
          <section class="landing-hero${collapseHeroForLiveDemoCta && (connecting || live) ? " is-call-focus" : ""}" aria-label="${escapeHtml(copy("rt_hero_section_aria", "Hammer Drive live voice demo"))}">
            <div class="hero-voice-card hero-glass__panel${live ? " is-open is-live-session" : ""}" id="glassVoice">
                <div class="hero-glass__panel-inner">
                  <div class="hero-glass__live voice-body voice-body--resolution">
                    ${!live ? `<p class="voice-hint">${escapeHtml(
                      activeVoiceScenario === "pen"
                        ? copy(
                            "rt_voice_hint_pen",
                            "Pen challenge — you're the buyer. Tyler sells the Hammer Pen. Push back.",
                          )
                        : copy(
                            "rt_voice_hint",
                            "Tap the mic and ask about leads, follow-up, Facebook AIA, or integrations.",
                          ),
                    )}</p>` : ""}
                    <div class="call-row voice-stage${live ? " voice-stage--live" : ""}">
                      ${live
                          ? `<div class="voice-liquid-orb" aria-hidden="true">
                              <div class="voice-liquid-orb__clip">
                                <div class="call-hero-zone voice-stage__glow" aria-hidden="true"></div>
                                <div class="voice-stage__mesh" aria-hidden="true"></div>
                                <div class="voice-audio-visualizer voice-stage__visualizer is-active" aria-hidden="true">
                                  <span class="voice-audio-visualizer__aura voice-audio-visualizer__aura_speaking">
                                    <span class="voice-audio-visualizer__ink" aria-hidden="true"></span>
                                    <span class="voice-audio-visualizer__grain" aria-hidden="true"></span>
                                    <span class="voice-audio-visualizer__core" aria-hidden="true"></span>
                                  </span>
                                </div>
                                <span class="voice-stage__ambient-listen" aria-hidden="true"></span>
                              </div>
                              <span class="voice-liquid-orb__frost" aria-hidden="true"></span>
                              <span class="voice-liquid-orb__glass" aria-hidden="true"></span>
                              <span class="voice-liquid-orb__shade" aria-hidden="true"></span>
                              <span class="voice-liquid-orb__noise" aria-hidden="true"></span>
                              <span class="voice-liquid-orb__rim" aria-hidden="true"></span>
                            </div>
                            <div class="btn-call-orb-caption btn-call-orb-caption--stage">
                              <span class="btn-call-orb-caption__title">${escapeHtml(copy("rt_voice_orb_title", "Tyler"))}</span>
                            </div>`
                          : `<div class="call-hero-zone voice-stage__glow" aria-hidden="true"></div>
                            <div class="voice-stage__mesh" aria-hidden="true"></div>`}
                      <div class="call-stack${live ? " call-stack--live" : ""}${live && assistantSpeaking ? " is-assistant-speaking" : ""}">
                        ${!live ? `<div class="btn-call-shell${connecting ? " is-connecting" : ""}">
                          <span class="btn-call-orbit btn-call-orbit--a" aria-hidden="true"></span>
                          <span class="btn-call-orbit btn-call-orbit--b" aria-hidden="true"></span>
                          <span class="btn-call-orbit btn-call-orbit--c" aria-hidden="true"></span>
                          <button type="button" class="btn-call${connecting ? " is-connecting" : ""}" id="callBtnInner" data-voice-scenario="hammer"${connecting ? " disabled" : ""}
                            aria-label="${connecting ? escapeHtml(copy("rt_call_aria_connecting", "Connecting")) : escapeHtml(copy("rt_call_aria_start", "Start voice call"))}">
                            <span class="btn-call-core">
                              <span class="btn-call-core__shine" aria-hidden="true"></span>
                              <span class="btn-call-core__inner">
                                ${connecting ? iconCallConnecting : iconCallIdle}
                              </span>
                            </span>
                          </button>
                        </div>` : ""}
                        ${!live ? `
                        <p class="call-prompt${connecting ? " is-connecting" : ""}" aria-live="polite">
                          <span class="call-prompt__main">${connecting ? escapeHtml(copy("rt_call_prompt_connecting", "Connecting")) : escapeHtml(copy("rt_call_prompt_tap", "Tap to talk"))}</span>
                          <span class="call-prompt__sub">${connecting ? escapeHtml(copy("rt_call_prompt_connecting_sub", "Securing your voice session")) : escapeHtml(copy("rt_call_prompt_mic_sub", "Allow microphone when prompted"))}</span>
                        </p>` : ""}
                        <div class="listen-indicator${live ? " is-visible" : ""}" ${live ? `role="status" aria-label="${escapeHtml(copy("rt_listen_label", "Live"))}"` : 'aria-hidden="true"'}>
                          ${(() => {
                            const sub = copy("rt_listen_sub", "").trim();
                            return sub
                              ? `<p class="listen-indicator-sub">${escapeHtml(sub)}</p>`
                              : "";
                          })()}
                        </div>
                      </div>
                    </div>
                  </div>
                </div>
              </div>

            ${renderHeroTitleHtml()}

            <button type="button" class="hero-glass__voice landing-cta${live ? " is-live" : ""}${live && !CHAT_REDUCE_MOTION ? " mic-reactive" : ""}${connecting ? " is-connecting" : ""}" id="footerPrimary" data-voice-scenario="pen"${connecting ? " disabled" : ""}
              aria-label="${connecting ? escapeHtml(copy("rt_call_aria_connecting", "Connecting")) : live ? escapeHtml(copy("rt_call_aria_end", "End call")) : escapeHtml(copy("rt_landing_cta", "Take the Challenge"))}">
              <span class="landing-cta__wave-slot" aria-hidden="true">${iconGlassVoiceWave}</span>
              <span class="landing-cta__label">${live ? escapeHtml(copy("rt_footer_primary_live", "On call")) : escapeHtml(copy("rt_landing_cta", "Take the Challenge"))}</span>
            </button>

            <div class="landing-hero__interaction">
            <div class="hero-sub-wrap">
              <p class="landing-hero__sub">${escapeHtml(copy("rt_hero_sub_pills", "Chat with our AI or start a live voice call, grounded in Hammer product knowledge."))}</p>
            </div>
            <div class="hero-glass">
              <div class="hero-glass__chat" id="glassChat">
                ${renderGlassChatHtml()}
              </div>

              <div class="hero-glass__input-row">
                <form class="hero-glass__input hero-glass__input--live" id="glassChatForm">
                  <button type="button" class="hero-glass__input-icon${live ? " is-live" : ""}${connecting ? " is-connecting" : ""}" id="glassMicBtn" data-voice-scenario="hammer"${connecting ? " disabled" : ""}
                    aria-label="${connecting ? escapeHtml(copy("rt_call_aria_connecting", "Connecting")) : live ? escapeHtml(copy("rt_call_aria_end", "End call")) : escapeHtml(copy("rt_glass_mic_aria", "Start live voice demo"))}">
                    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75"><path d="M12 1a3 3 0 0 0-3 3v8a3 3 0 0 0 6 0V4a3 3 0 0 0-3-3z"/><path d="M19 10v2a7 7 0 0 1-14 0v-2"/></svg>
                  </button>
                  <input type="text" class="hero-glass__input-field" id="glassChatInput" name="message"
                    placeholder="${escapeHtml(CHAT_REDUCE_MOTION ? glassPlaceholderStatic() : "")}"
                    aria-label="${escapeHtml(copy("rt_glass_input_aria", "Message Hammer AI assistant"))}"
                    value="${escapeHtml(chatDraft)}"
                    ${chatInteractionLocked() ? "disabled" : ""}
                    autocomplete="off" />
                  <button type="submit" class="hero-glass__input-send" id="glassChatSend" ${chatInteractionLocked() || !chatDraft.trim() ? "disabled" : ""}
                    aria-label="${escapeHtml(copy("rt_glass_send_aria", "Send message"))}">
                    <span class="hero-glass__input-send-icon" aria-hidden="true">
                      <svg viewBox="0 0 24 24" fill="none" xmlns="http://www.w3.org/2000/svg">
                        <path d="M4.5 19.5 19.5 12 4.5 4.5v5.5L15 12l-10.5 2v5.5z" fill="currentColor" stroke="currentColor" stroke-width="1.25" stroke-linejoin="round"/>
                      </svg>
                    </span>
                  </button>
                </form>
              </div>
            </div>
            </div>
          </section>
        </main>
        <footer class="site-footer" role="contentinfo">
          <nav class="site-footer__nav" aria-label="${escapeHtml(copy("rt_site_footer_aria", "Legal and account"))}">
            <button type="button" class="site-footer__link" data-panel="terms" aria-expanded="${openNavPanel === "terms"}" aria-controls="navPanelTerms" id="footerOpenTerms">${escapeHtml(copy("rt_site_footer_terms", "Terms of Service"))}</button>
            <button type="button" class="site-footer__link" data-panel="privacy" aria-expanded="${openNavPanel === "privacy"}" aria-controls="navPanelPrivacy" id="footerOpenPrivacy">${escapeHtml(copy("rt_site_footer_privacy", "Privacy Policy"))}</button>
            <a class="site-footer__link site-footer__link--accent" href="https://hammertime.com/login" target="_blank" rel="noopener noreferrer">${escapeHtml(copy("rt_site_footer_login", "Login"))}</a>
          </nav>
        </footer>
        <div class="lead-modal-layer${leadModalOpen ? " is-open" : ""}" aria-hidden="${leadModalOpen ? "false" : "true"}">
          <div class="lead-modal-backdrop" data-lead-close tabindex="-1" aria-hidden="true"></div>
          <div
            class="lead-modal"
            role="dialog"
            aria-modal="true"
            aria-labelledby="leadModalTitle"
            id="leadModalDialog">
            <div class="lead-modal__glow" aria-hidden="true"></div>
            <button type="button" class="lead-modal__close" data-lead-close aria-label="${escapeHtml(copy("rt_lead_modal_close_aria", "Close"))}">
              <svg width="14" height="14" viewBox="0 0 14 14" fill="none" aria-hidden="true"><path d="M1 1l12 12M13 1L1 13" stroke="currentColor" stroke-width="1.75" stroke-linecap="round"/></svg>
            </button>
            <h2 id="leadModalTitle" class="lead-modal__title">${escapeHtml(copy("rt_lead_modal_title", "Get started with Hammer"))}</h2>
            <form class="lead-modal__form" id="leadForm" novalidate>
              <label class="lead-field">
                <span class="lead-field__label">${escapeHtml(copy("rt_lead_field_name", "Name"))} <span class="lead-req" aria-hidden="true">*</span></span>
                <input type="text" name="name" class="lead-input" autocomplete="name" required maxlength="120"
                  aria-required="true" />
              </label>
              <label class="lead-field">
                <span class="lead-field__label">${escapeHtml(copy("rt_lead_field_phone", "Phone"))} <span class="lead-req" aria-hidden="true">*</span></span>
                <input type="tel" name="phone" class="lead-input" autocomplete="tel" required inputmode="tel" maxlength="32"
                  placeholder="${escapeHtml(copy("rt_lead_phone_ph", "(555) 010-1234"))}" aria-required="true" />
              </label>
              <label class="lead-field">
                <span class="lead-field__label">${escapeHtml(copy("rt_lead_field_email", "Email"))} <span class="lead-req" aria-hidden="true">*</span></span>
                <input type="email" name="email" class="lead-input" autocomplete="email" required maxlength="200"
                  aria-required="true" />
              </label>
              <label class="lead-field">
                <span class="lead-field__label">${escapeHtml(copy("rt_lead_field_website", "Dealership Website"))} <span class="lead-req" aria-hidden="true">*</span></span>
                <input type="url" name="website" class="lead-input" autocomplete="url" required maxlength="300"
                  placeholder="${escapeHtml(copy("rt_lead_website_ph", "https://"))}" aria-required="true" />
              </label>
              <label class="lead-field">
                <span class="lead-field__label">${escapeHtml(copy("rt_lead_field_role", "Position Title"))} <span class="lead-req" aria-hidden="true">*</span></span>
                <div class="lead-select-wrap">
                  <select name="role" class="lead-input lead-input--select" required aria-required="true">
                    <option value="">${escapeHtml(copy("rt_lead_role_placeholder", "Select your role"))}</option>
                    <option value="dealer-principal">${escapeHtml(copy("rt_lead_role_dp", "Dealer Principal"))}</option>
                    <option value="general-manager">${escapeHtml(copy("rt_lead_role_gm", "General Manager"))}</option>
                    <option value="sales-manager">${escapeHtml(copy("rt_lead_role_sm", "Sales Manager"))}</option>
                    <option value="bdc">${escapeHtml(copy("rt_lead_role_bdc", "BDC / Internet Manager"))}</option>
                    <option value="marketing">${escapeHtml(copy("rt_lead_role_mkt", "Marketing"))}</option>
                    <option value="other">${escapeHtml(copy("rt_lead_role_other", "Other"))}</option>
                  </select>
                </div>
              </label>
              <button type="submit" class="lead-submit"><span class="lead-submit__label">${escapeHtml(copy("rt_lead_submit", "Submit"))}</span></button>
            </form>
            <div class="lead-google-badge">
              <div class="lead-google-badge__top">
                <span class="lead-google-badge__brand">
                  <svg class="lead-google-badge__g" viewBox="0 0 24 24" aria-hidden="true" width="20" height="20">
                    <path fill="#4285F4" d="M22.56 12.25c0-.78-.07-1.53-.2-2.25H12v4.26h5.92c-.26 1.37-1.04 2.53-2.21 3.31v2.77h3.57c2.08-1.92 3.28-4.74 3.28-8.09z"/>
                    <path fill="#34A853" d="M12 23c2.97 0 5.46-.98 7.28-2.66l-3.57-2.77c-.98.66-2.23 1.06-3.71 1.06-2.86 0-5.29-1.93-6.16-4.53H2.18v2.84C3.99 20.53 7.7 23 12 23z"/>
                    <path fill="#FBBC05" d="M5.84 14.09c-.22-.66-.35-1.36-.35-2.09s.13-1.43.35-2.09V7.07H2.18C1.43 8.55 1 10.22 1 12s.43 3.45 1.18 4.93l2.85-2.22.81-.62z"/>
                    <path fill="#EA4335" d="M12 5.38c1.62 0 3.06.56 4.21 1.64l3.15-3.15C17.45 2.09 14.97 1 12 1 7.7 1 3.99 3.47 2.18 7.07l3.66 2.84c.87-2.6 3.3-4.53 6.16-4.53z"/>
                  </svg>
                  ${escapeHtml(copy("rt_lead_google_wordmark", "Google"))}
                </span>
                <span class="lead-google-badge__stars" aria-hidden="true">★★★★★</span>
                <span class="lead-google-badge__score">${escapeHtml(copy("rt_lead_rating", "4.6"))}</span>
              </div>
              <p class="lead-google-badge__reviews">${escapeHtml(copy("rt_lead_reviews_line", "266 reviews"))}</p>
            </div>
          </div>
        </div>
      </div>`;

    root.querySelectorAll<HTMLButtonElement>("button[data-panel]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const panel = btn.dataset.panel as NavPanelId | undefined;
        if (!panel) return;
        leadModalOpen = false;
        document.body.style.overflow = "";
        openNavPanel = openNavPanel === panel ? null : panel;
        render();
      });
    });

    root.querySelectorAll<HTMLElement>("[data-action=\"close\"]").forEach((el) => {
      el.addEventListener("click", () => {
        leadModalOpen = false;
        document.body.style.overflow = "";
        closeNavPanel();
      });
    });

    root.querySelector("#callBtnInner")?.addEventListener("click", (e) => onCallClick(e, "hammer"));

    // Make the entire shell orbit area clickable, not just the inner button pill.
    // Guard: skip if the click already came from the inner button (would double-fire).
    const callShell = root.querySelector<HTMLElement>(".btn-call-shell");
    if (callShell) {
      callShell.addEventListener("click", (e) => {
        if ((e.target as HTMLElement).closest("#callBtnInner")) return;
        onCallClick(e, "hammer");
      });
    }

    wireGlassChat();
    wireTryButtons();
    wireLeadModal();
    refreshChatUi = render;
    voiceUiRefresh = render;
  }

  async function startCall() {
    if (uiState === "connecting" || uiState === "live") return;
    resetPenHammerCloseState();
    uiState = "connecting";
    errorDetail = "";
    statusText = copy("rt_status_connecting", "Requesting secure session token.");
    render();

    try {
      const isPenChallenge = activeVoiceScenario === "pen";
      if (isPenChallenge && _cachedWikiContext === null) {
        void fetchWikiContext().then((ctx) => {
          _cachedWikiContext = ctx;
        });
      }
      const wikiPromise =
        isPenChallenge || REALTIME_PLAYGROUND_PARITY
          ? Promise.resolve("")
          : _cachedWikiContext !== null
            ? Promise.resolve(_cachedWikiContext)
            : fetchWikiContext();

      const [apiKey, wikiContext] = await Promise.all([getToken(), wikiPromise]);

      const agentTools = REALTIME_PLAYGROUND_PARITY
        ? []
        : isPenChallenge
          ? PEN_CHALLENGE_TOOLS
          : HAMMER_VOICE_TOOLS;

      const agent = new RealtimeAgent({
        name: "Tyler",
        instructions: realtimeAgentInstructions(activeVoiceScenario, selectedMode, wikiContext),
        tools: agentTools,
      });

      voiceCaptureStream = await navigator.mediaDevices.getUserMedia({
        audio: {
          echoCancellation: true,
          noiseSuppression: true,
          autoGainControl: true,
        },
      });

      const transport = new OpenAIRealtimeWebRTC({ mediaStream: voiceCaptureStream });

      const rtSession = new RealtimeSession(agent, {
        model: "gpt-realtime-2",
        transport,
        config: {
          outputModalities: ["audio"],
          ...(REALTIME_PLAYGROUND_PARITY ? {} : { reasoning: { effort: "minimal" as const } }),
          parallelToolCalls: true,
          audio: {
            input: {
              format: "pcm16",
              transcription: { model: "gpt-4o-mini-transcribe" },
              turnDetection: {
                type: "semantic_vad",
                eagerness: REALTIME_PLAYGROUND_PARITY ? "medium" : "high",
              },
            },
            output: { format: "pcm16", voice: REALTIME_VOICE, speed: REALTIME_VOICE_SPEED },
          },
        },
      });

      rtSession.on("audio_start", () => {
        clearAssistantSpeakingDebounce();
        setAssistantSpeakingUi(true);
      });
      rtSession.on("audio_stopped", () => {
        clearAssistantSpeakingDebounce();
        setAssistantSpeakingUi(false);
      });
      rtSession.on("audio_interrupted", () => {
        clearAssistantSpeakingDebounce();
        setAssistantSpeakingUi(false);
      });

      rtSession.on("transport_event", (event: unknown) => {
        if (!event || typeof event !== "object" || !("type" in event)) return;
        const t = String((event as { type?: string }).type);
        if (t === "response.output_audio.delta") {
          clearAssistantSpeakingDebounce();
          setAssistantSpeakingUi(true);
          return;
        }
        if (t === "response.output_audio.done") {
          assistantSpeakingClearTimer = window.setTimeout(() => {
            assistantSpeakingClearTimer = null;
            setAssistantSpeakingUi(false);
          }, 160);
          return;
        }
        if (t === "output_audio_buffer.cleared" || t === "output_audio_buffer.stopped") {
          clearAssistantSpeakingDebounce();
          setAssistantSpeakingUi(false);
        }
      });

      rtSession.on("error", (_ctx, ev) => {
        console.error(ev);
        clearAssistantSpeakingDebounce();
        assistantSpeaking = false;
        collapseHeroForLiveDemoCta = false;
        stopFooterMicVisualization();
        stopVoiceReactiveUi();
        try {
          rtSession.close();
        } catch {
          /* ignore */
        }
        if (session === rtSession) session = null;
        releaseVoiceCaptureStream();
        errorDetail =
          typeof ev === "object" && ev !== null && "message" in ev
            ? String((ev as { message: unknown }).message)
            : String(ev);
        uiState = "error";
        render();
      });

      await rtSession.connect({ apiKey, model: "gpt-realtime-2" });
      session = rtSession;
      uiState = "live";
      statusText =
        activeVoiceScenario === "pen"
          ? copy(
              "rt_status_live_pen",
              "Pen challenge live — you're the buyer. Push back on Tyler anytime.",
            )
          : copy("rt_status_live", "Live — speak anytime. Tap the circle to end the call.");
      try {
        if (typeof rtSession.transport.requestResponse === "function") {
          rtSession.transport.requestResponse();
        } else {
          rtSession.transport.sendEvent({ type: "response.create" });
        }
      } catch (e) {
        console.warn("requestResponse after connect failed", e);
      }
      render();
      startFooterMicVisualization(voiceCaptureStream);

      const beginReactiveUi = (): void => {
        startVoiceReactiveUi();
      };

      // Tap the WebRTC remote audio track for assistant output metering (Stream tutorial step 6).
      try {
        const connState = transport.connectionState;
        if (connState.status === "connected" && connState.peerConnection) {
          const pc = connState.peerConnection;
          const audioReceivers = pc
            .getReceivers()
            .filter((r) => r.track?.kind === "audio" && r.track.readyState !== "ended");
          if (audioReceivers.length > 0) {
            setupOrbAmplitude(new MediaStream(audioReceivers.map((r) => r.track)));
            beginReactiveUi();
          } else {
            const onRemoteTrack = (e: RTCTrackEvent): void => {
              if (e.track.kind === "audio") {
                pc.removeEventListener("track", onRemoteTrack);
                setupOrbAmplitude(new MediaStream([e.track]));
                beginReactiveUi();
              }
            };
            pc.addEventListener("track", onRemoteTrack);
            beginReactiveUi();
          }
        } else {
          beginReactiveUi();
        }
      } catch {
        beginReactiveUi();
      }
    } catch (e) {
      console.error(e);
      clearAssistantSpeakingDebounce();
      assistantSpeaking = false;
      collapseHeroForLiveDemoCta = false;
      stopFooterMicVisualization();
      stopVoiceReactiveUi();
      releaseVoiceCaptureStream();
      uiState = "error";
      errorDetail =
        e instanceof Error ? e.message : copy("rt_status_error_generic", "Could not start the voice session.");
      session = null;
      render();
    }
  }

  function endCall() {
    clearAssistantSpeakingDebounce();
    stopFooterMicVisualization();
    stopVoiceReactiveUi();
    resetPenHammerCloseState();
    if (session) {
      try {
        session.close();
      } catch {
        /* ignore */
      }
      session = null;
    }
    releaseVoiceCaptureStream();
    assistantSpeaking = false;
    collapseHeroForLiveDemoCta = false;
    uiState = "idle";
    errorDetail = "";
    statusText = copy("rt_status_call_ended", "Call ended. Start again when you are ready.");
    render();
  }

  function onCallClick(ev?: Event, scenario?: VoiceScenario) {
    if (scenario !== undefined) {
      activeVoiceScenario = scenario;
    } else if (ev) {
      applyVoiceScenarioFromClick(ev.target);
    }
    if (uiState === "connecting") return;
    if (uiState === "live") {
      endCall();
    } else {
      void startCall();
    }
  }

  window.addEventListener("keydown", onKeyDown);
  render();
}

void (async () => {
  // Fire pre-fetches in the background immediately — token and wiki context
  // will be ready by the time the user clicks "Start Call".
  void _mintToken()
    .then(value => { _cachedToken = { value, fetchedAt: Date.now() }; })
    .catch(() => {});
  if (initialVoiceScenario() !== "pen") {
    void fetchWikiContext()
      .then(ctx => { _cachedWikiContext = ctx; })
      .catch(() => {});
  }

  await loadSiteCopy();
  statusText = copy(
    "rt_status_idle",
    "Allow microphone access when prompted, then start the call.",
  );
  mount();
})();
