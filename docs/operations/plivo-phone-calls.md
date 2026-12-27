# Phone calls through Plivo (LiveKit SIP)

**Xplosys** · Copyright © 2026 Xplosys. All rights reserved. · Confidential – Proprietary to Xplosys

XploVoice has no Plivo-specific adapter: Plivo Zentrunk is an ordinary SIP trunk, and calls reach agents through
LiveKit SIP (ADR-0009). The path is:

```
caller ──PSTN──> Plivo number ──SIP (TCP 5060)──> sip (livekit/sip) ──Redis──> livekit ──webhook──> api
                                                                          room xvin_<random>  ──> voice-worker
```

LiveKit SIP puts every inbound caller in a new room named `xvin_<random>` (the dispatch rule XploVoice creates
for the trunk). LiveKit's `participant_joined` webhook tells the API, which finds the number, its inbound route and
agent, and dispatches the voice worker. Outbound calls (campaigns) use the trunk's LiveKit outbound trunk.

## Before you start

- **The server must be in India for an Indian number.** Plivo requires calls to and from Indian numbers to have
  their SIP and media terminated on infrastructure in India; otherwise calls fail with hangup code **4590**.
  The Plivo account must also be in the India data region, and the number needs completed KYC.
- Plivo sends inbound calls over **TCP**, signalling on 5060. Audio is PCMU/PCMA over RTP.
- Plivo does not answer digest challenges on inbound calls, so inbound calls are accepted by source address. Two-way
  trunks in XploVoice therefore use the username and password only for outbound calls.

## 1. Server

1. Firewall (ufw and, on Hostinger, the hPanel VPS firewall): allow 5060/udp, 5060/tcp and 20000-20100/udp. If you know Plivo's
   signalling addresses for your region, allow 5060 only from them.
2. `infra/env/livekit.production.yaml`: add the Redis block from `livekit.production.yaml.example` (LiveKit SIP
   and LiveKit talk over Redis):

   ```yaml
   redis:
     address: redis:6379
     db: 2
   ```
3. `cp infra/env/sip.production.yaml.example infra/env/sip.production.yaml` and put the same LiveKit API key and
   secret in it as in `livekit.production.yaml`. Keep it mode 600; it is git-ignored.
4. Deploy as usual (`infra/deploy/deploy.sh production <tag>`): it starts `sip` when `sip.production.yaml` exists.
   To start it without a release:

   ```
   docker compose -f infra/compose/docker-compose.prod.yml up -d --no-deps livekit
   docker compose -f infra/compose/docker-compose.prod.yml --profile sip up -d --no-deps sip
   docker compose -f infra/compose/docker-compose.prod.yml logs -f sip   # "sip signaling listening" and the public IP
   ```

## 2. Plivo console (cx.plivo.com)

**Inbound (Plivo → XploVoice)**

1. Zentrunk → Inbound trunks → Origination URIs: add `<LiveKit host>:5060;transport=tcp`, for example
   `voice.xplosys.tech:5060;transport=tcp` (the name must resolve to the server; Caddy is not involved).
2. Create an inbound trunk with that URI as its primary URI.
3. Phone Numbers → Your numbers → the number → Application type **Zentrunk / SIP trunk** → the inbound trunk.

**Outbound (XploVoice → Plivo), only for campaigns**

1. Zentrunk → Credentials: create a username (5–20 letters and digits) and password (5–20 characters, at least one
   of `~!@#$%^&*()_+`).
2. Create an outbound trunk with that credential (leave secure trunking off unless LiveKit SIP has TLS set up).
3. Copy the trunk's **Termination SIP domain** (`<id>.zt.plivo.com`).

## 3. XploVoice (Phone numbers page)

1. **Add a trunk**: type *SIP trunk*, direction *Inbound and outbound* (or *Inbound only*), carrier SIP address =
   the termination domain from above (outbound only), transport *TCP*, username and password from the Plivo
   credential. Leave *Allowed carrier IPs* empty for the first test call, then fill in the source address that the
   `sip` logs show for Plivo and save again.
2. The trunk should show *Synced*: XploVoice created the LiveKit inbound trunk, the `xvin_` dispatch rule and the
   outbound trunk.
3. **Add a number** on that trunk in E.164 (`+918065583130`), *Receives calls* on, and give it an inbound route to a
   published agent.

## 4. Test

Call the number. Expected: the `sip` log shows the INVITE and `200 OK`, the API log shows the LiveKit webhook
routed (`dispatched`), and the call appears on the Calls page. If it fails:

| Symptom | Likely cause |
|---|---|
| Nothing in the `sip` log | Firewall or origination URI; check Plivo's Zentrunk debug logs |
| Plivo hangup 4590 | Server not in India (Indian numbers) |
| `sip` log: no trunk matched / 404 | The number isn't on a synced XploVoice trunk, or *Allowed carrier IPs* doesn't include Plivo's address |
| Call connects then silence | 20000–20100/udp closed, or the server's public IP wasn't detected (set `nat_1_to_1_ip` in `sip.production.yaml`) |
| Call answered, no agent | The number has no active inbound route to a published agent; see the call record |
