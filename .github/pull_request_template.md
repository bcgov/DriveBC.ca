### 📝 Submitter

#### 🔗 JIRA Ticket
- [ ] **Ticket Link:** [Paste JIRA Link Here](https://moti-imb.atlassian.net/browse/DBC22-XXXX)

---

#### ✅ Quality Assurance & Requirements
- [ ] **Requirements Met:** I have confirmed that all acceptance criteria from the JIRA ticket are fulfilled.
- [ ] **Tested desktop** in local or dev envs 
- [ ] **Tested mobile** in local or dev envs 
- [ ] **Ran unit tests** locally
- [ ] **SonarCloud:** I have verified that the SonarCloud analysis is clean/passing for this branch.

#### ⚙️ Configuration & Environment
- [ ] **New Env Variables:** Does this PR require new environment variables? (Yes/No)
  > *If yes, please list them here and ensure they are added to secret manager, the `.env.example`.* and the Vault by an STA. 

#### 🌐 Per-PR Preview Environment
- [ ] **Specific RIDE instance (optional):** If needed, add `RIDE PR-<number>` to the PR title (for example, `RIDE PR-123`) **before adding the `Preview` label**. Use the RIDE PR number; without it, the preview uses the dev RIDE feed. If the `Preview` label was added before setting the title, remove it and wait for the environment to be cleaned up; then update the title and add the label again.
- [ ] **Preview environment requested:** Add the `Preview` label to create a per-PR environment. This is available for open PRs from this repository; removing the label tears the environment down.
- For stacked PRs, add the `Preview` label only to the top PR in the stack.

#### 🧪 How to Test (if required)
1. Step one...
2. Step two...

---

### 🔍 PR Reviewer Checklist
- [ ] Reviewed code for logic and cleanliness
- [ ] Re-tested desktop/mobile in local or dev envs
- [ ] Verified no new console warnings/errors
- [ ] Confirmed that any new env variables are understood/documented
- [ ] Checked whether a rebase is required; if needed, rebased and reran relevant checks before QA handoff

### 🧪 QA Sign-off
> After code review, send the PR to QA. Final approval and merge should happen only after QA signs off.
> QA sign-off confirms that the code is ready for production release once merged to `main`.
- [ ] QA tested the per-PR preview environment (or documented why it was not applicable)
- [ ] QA confirmed the acceptance criteria and signed off