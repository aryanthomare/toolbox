# Agent in the web page: design

Status: approved by the owner on 2026-12-23.

**Goal:** the owner can ask an agent to find, add and research parts from the Toolbox page, on a computer or phone, using the LLM on their Mac.

**Not included:** photos in the chat (the Mac's model can't read images), several jobs at once, scheduled research, and running a model on the computer that hosts Toolbox.

## What the owner sees

- **Ask agent** on the library page opens the agent page: a list of chats and a message box.
- **Research** on a part's page starts a chat with "Research <name> (<id>) in Toolbox".
- A chat shows messages, short steps such as "Searched your library", and approval cards. The model's reasoning is hidden.
- **Stop** ends the current job. **Delete** removes a chat after a confirmation.
- Jobs continue when the page is closed. Reopening the chat shows progress and any waiting approval.
- One job runs at a time, because the Mac's server handles one request at a time. Others show "Waiting".

## Approvals

| The agent wants to | What happens |
|---|---|
| Search or read the library, read the research guide, open a public web page | Allowed |
| Write files in its own folder, correct CAD details, change a quantity | Allowed |
| Add or edit a part | Card with the full entry: **Allow** or **Refuse** |
| Run a command, including CAD scripts and model uploads | Card with the exact command, and the script's text if it wrote one |
| Upload to Onshape | Card, with the warning already used on the part's page |
| Read or write outside its folder | Card with the path |
| Open an address on this computer or the private network | Refused |
| Delete a part or mark it verified | Not possible: agents have no tool for it |

- Each approval covers one action. OpenCode's "always allow" isn't offered.
- Refusing stops the job, which is how OpenCode works. The owner can then say what to change.

## How it works

- **Approach chosen:** the Toolbox page with OpenCode behind it. Rejected: linking to OpenCode's own page (a general coding tool, and it would need its own access from outside), and writing our own agent (more to maintain). If OpenCode suits the Mac's model badly, our own agent can replace it behind the same page.
- `toolbox/agent.py` starts `opencode serve` on a free port at 127.0.0.1 with a new random password each time, and stops it with Toolbox. The browser never talks to OpenCode directly.
- OpenCode receives only `TOOLBOX_TOKEN` and `LLM_API_KEY`, never the Onshape keys.
- It works in the folder named by a new setting, `TOOLBOX_AGENT_DIR`, which holds its settings file. An example goes in `deploy/`. Without the setting, or if OpenCode isn't installed, the buttons are hidden and the rest of Toolbox works as before.
- New addresses under `/api/agent/`: list, create, read, send, approve, stop and delete. Only a person can use them. The agent token is refused, so the agent can't approve its own requests with it.
- The page asks for changes every 1.5 seconds while a job runs. OpenCode's live event stream was not used, because it loses events when a phone sleeps.
- OpenCode stores the chats. If Toolbox restarts, chats stay but a running job stops and says so.
- The OpenCode version is recorded, and the page warns if a different one is installed, because its API may change.

## When something goes wrong

- **The Mac or its model is off:** "Can't reach the model on your Mac. Check that it's on and its model server is running." The message can be sent again.
- **OpenCode stops:** it is restarted once, and the running job is marked as stopped.
- **The model is loading:** the chat says it is starting, because the first reply can take a minute.
- **The chat gets too long:** OpenCode shortens it automatically. The page suggests a new chat for each part.

## Remaining risks

- Commands run with the owner's own access to that computer. An approval card is only as good as the owner's reading of it, and a harmful web page could influence a script the agent writes. A locked-down place to run scripts is the next step if research becomes routine.
- An approved command could reach Toolbox at localhost, where no login is needed, and act as the owner.
- The Mac's model is heavily compressed and has 32k tokens of context. Whether it can finish a full research job is untested. Its sizes need checking.

## Testing

- Automated tests use a stand-in for OpenCode: approvals, refusals, one job at a time, the agent token being refused, no keys leaking to OpenCode, and each failure above.
- By hand: a real chat with the Mac's model, on a computer and at phone size, with one refused and one allowed approval, on a throwaway library.

## Checked before writing this (OpenCode 2.6.7)

Starting it with a password of our own, starting a chat, listing and answering approvals, refusing (nothing was added), allowing, reading the messages and deleting the chat all worked through its API with the Mac's model.
