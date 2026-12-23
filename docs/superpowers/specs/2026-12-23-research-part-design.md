# Research a part: design

Approved 2026-12-23.

**Goal:** any capable agent on the owner's computer can take a part in Toolbox and find trustworthy sizes, build a CAD model good enough for enclosures, and save it, without being steered through each part.

**How it starts:** the owner asks an agent in chat, such as "Research the Arduino Uno in Toolbox" or "Research everything without a CAD model".

**Approaches**

| Option | Trade-off | Decision |
|---|---|---|
| Chat only | Simplest. The agent must be open | Chosen |
| "Research" button on the part's page | Works from a phone, but only queues the part; an agent must still collect it | Later, if wanted. It would use the same instructions |

**How it works**
- The instructions live in one file, `.claude/skills/research-part/SKILL.md`. Claude Code loads it as a skill in this repo. Toolbox's `research_guide` tool returns the same text to any connected agent, so there is no second copy.
- Agents do the research and run the CAD script on their own machine. The server only stores the results.
- The test suite runs the example script in the instructions and checks that the server accepts its output.

**Rules**
- Every size has a source the agent opened. Guesses are labelled `estimated`, and photos are never measured.
- The agent asks when it can't tell which version the owner has.
- A request to research covers uploading the model. Changes to a part's name or specs, replacing a verified model, and Onshape uploads still need the owner's yes.
- Only the owner can mark a model verified.

**Not included:** a research button, scheduled research, and running agents on the server.
