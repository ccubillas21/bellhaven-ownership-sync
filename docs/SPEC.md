# Spec: Bellhaven ownership sync

*Draft written by Claude from my decisions of 12/09 and 12/10. I edit it until it says what I mean, and the build follows it.*

## What I'm building
Clipboard's sales team needs to know which parent company owns each facility, because selling to a chain goes through its corporate office. Facilities get bought, sold and renamed all the time, so the CRM drifts away from the truth.

I'm building a small system that compares Bellhaven Senior Living's website with the CRM every day. It proposes each fix with its evidence, and it writes a fix only after a person approves it.

I want to approach the data with as much caution as possible. A wrong write here can cause problems down the road, and the API has no delete.

## What "done" looks like
1. Each of the 35 locations on the website has exactly one active account under the Bellhaven parent.
2. Extra accounts for the same building are marked as duplicates. Accounts that left Bellhaven are linked or flagged.
3. The billing rule (CHOW) was followed every time.
4. A second run proposes nothing I already decided.
5. I reviewed every proposal myself, and the approved changes are in my copy of the CRM.

## What goes in
- **The website.** Every community page: name, address, city, state, zip and care offerings. I also read the administrator and the phone, but only as evidence. The list doesn't show every location, so I follow the links on the home page too. Then I check my count against the number the website states about itself (35).
- **The CRM, through its API.** All accounts and all contacts.

## What comes out
1. A list of proposals. Each one shows the evidence, the score and the reason, and carries a class in the brief's own words: confident match, match that needs a fix, no CRM account yet, no longer on the website, duplicate, or change of ownership.
2. A review page where I approve or reject each proposal.
3. Approved changes written to the CRM through the API, with a log of the values before and after.

## How I decide two records are the same facility

```mermaid
graph TD
  A[Website location] --> B{CRM account at the<br/>same full address?}
  B -- yes --> C{One more exact signal?<br/>name, administrator<br/>or phone}
  C -- yes --> D[Match: rule met]
  C -- no --> E[Comes to me with a score<br/>and a suggested fix]
  B -- no --> F{Account with the same<br/>name and city?}
  F -- yes --> E
  F -- no --> G[Propose: create<br/>under Bellhaven]
  D --> H{Parent is Bellhaven?}
  H -- yes --> I[Fix the name<br/>if it differs]
  H -- no --> J{Revenue history AND<br/>money owed?}
  J -- no --> K[Re-parent the account]
  J -- yes --> L[CHOW: leave it untouched,<br/>create a new account,<br/>link old to new]
  classDef q fill:#EBCB8B,stroke:#2E3440,color:#2E3440
  classDef ok fill:#A3BE8C,stroke:#2E3440,color:#2E3440
  classDef warn fill:#BF616A,stroke:#2E3440,color:#ECEFF4
  classDef me fill:#88C0D0,stroke:#2E3440,color:#2E3440
  classDef n fill:#D8DEE9,stroke:#2E3440,color:#2E3440
  class B,C,F,H,J q
  class I,K,G ok
  class L warn
  class E me
  class A,D n
```

1. A match needs the exact full address (cleaned street and zip) plus one more exact signal: the name, the administrator or the phone.
2. Nothing fuzzy decides. A person's name has to match exactly, because the data has look-alikes.
3. When the rule isn't met, the card comes to me with the system's suggested fix. I see its choice and I have the final say: approve it, reject it, or set Needs Review.
4. The system never proposes a new account while an account with the same name and city exists.
5. Every card shows a score out of 100 with its breakdown, so I can see what adds up and where confidence drops. It is a points tally, not a probability.

| Exact match on | Points |
|---|---|
| Street, after cleanup | 40 |
| Zip | 15 |
| Name | 20 |
| Administrator | 15 |
| Phone | 10 |
| Several CRM accounts share the address | −10 |
| Different state | score is 0 |

The points live in one config file, so they are easy to change. My calls on the specific accounts are in `DECISIONS.md`.

## What each finding turns into
- **Same facility, name differs.** Rename the account to the website's name.
- **Same facility, wrong parent or no parent.** The billing rule decides:
  - If the account has revenue history and money still owed, I don't touch it. I create a new account under Bellhaven and set `chow_current_account` on the old one to the new one.
  - If it has no revenue history, or nothing owed, I change the parent directly.
- **Several accounts at one address.** The one with the highest score is kept. The others get `duplicate_of_account` set to it and status Inactive. A tie comes to me. If a duplicate still holds contacts, its note names them and the account that was kept. An account with revenue history and money owed is never marked as a duplicate by this rule. It comes to me, because billing needs it preserved.
- **On the website, no account.** Create one under Bellhaven with the website's name, address and phone, and the care type mapped to the CRM's words (Short-Term Rehabilitation & Nursing is Skilled Nursing, and Memory Support is Memory Care).
- **Under Bellhaven, not on the website.**
  - If another operator's account sits at the same address, I treat the facility as sold. With revenue history and money owed, I only link the old account to the buyer's account and change nothing else. Without them, the card comes to me.
  - If there is no other account at that address, I set Needs Review with a note, because I can't tell sold from closed.
- **Address differences.** A cosmetic one, like Rd and Road, is left alone. A real one, like a wrong zip, is proposed as a fix. When the CRM holds a PO Box, the card offers both choices: replace it with the street address, or keep it and put the street address in the note. I keep the PO Box, because it is the billing address.
- **Care type.** If the CRM's care type is none of the website's offerings, the fix is proposed.
- **Phones and administrators** are never changed. They are evidence.

## Safety
Both the AI and I can be wrong, so the important checks live in the code and not in either of us.
1. Nothing writes without my approval. A dry run is the default.
2. Tests never touch the real CRM. They run against a fake one.
3. The first real write is a canary: one rename, read back and compared.
4. After every write, the account is read back and checked. The old values are kept, so an update can be reverted.
5. The code refuses three things no matter who approves: re-parenting an account with revenue history and money owed, creating a second account for the same facility, and changing anything on a CHOW account except the link.
6. Before a write, the account is fetched again. If it changed since the proposal was made, the proposal is marked stale.
7. If the scraper's count doesn't match the number the website states about itself, the run stops and proposes nothing. The same happens if more than 3 locations disappear between two runs, because that looks like a broken scrape and not like a sale. One or two missing locations are normal: a sale is exactly what this system is for.
8. A final check confirms that each of the 35 locations has one active Bellhaven account, and that no account with revenue history and money owed changed parent.

## Running it every day
- A schedule runs the pipeline once a day. The run only proposes. A person approves in the review app.
- Every decision I make, approve or reject, is saved with a fingerprint of the proposal. The next run skips anything already decided, and it skips accounts already marked as a duplicate or a CHOW.
- A rejected proposal comes back only if the evidence changes.

## What I'm leaving out on purpose
- Moving contacts when two accounts are deduplicated, and updating administrators from the website.
- Syncing phone numbers.
- Waiting until a location has been missing for several days before flagging it.
- Any AI call inside the pipeline. I used AI to build it and to check it.

## Choices that were proposals when I approved this spec
These eight were the AI's proposals, not my decisions. All eight were built as written.
1. In a cluster, the highest score is kept, and a tie comes to me.
2. An account is flagged the first day it is missing from the website.
3. Notes are added with the date and the source, and never overwrite an existing note.
4. Decisions and the audit log live in a small local database file. The schedule is a cron line at 6:00 AM.
5. A care type that doesn't match the website is proposed as a fix. No account needs it today.
6. A sold facility with no billing history comes to me instead of being decided by a rule. No account needs it today.
7. The run stops when more than 3 locations disappear at once. One or two are treated as real.
8. A duplicate that has revenue history and money owed comes to me instead of going Inactive. No account needs it today.
