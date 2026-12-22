# Choosing listeners, readers and decision models

Use **Stack → Models** on the station to see which providers are registered.
The same controls work in a narrow window. Direct requests require the local
operator connection and an active workspace. Opening the page reads local
state. Only **Discover** or **Refresh** checks the signed-in account from
this panel.

For offline work, leave the direct roles on **Use Oída settings**, choose
local owner models and keep external processing off. Neither CLI is required.
To add a provider, follow the private registration and limits instructions for
[Codex](codex-listening.md) or [Antigravity](antigravity-listening.md).
Restart Khipu after changing registration. Keep sign-in credentials in the CLI.

## Try a comparison without starting a run

1. In **Listening → Direct WAV listening**, choose a cleared 16-bit PCM WAV
   with one or two channels at 8–48 kHz. Choose up to 60 seconds and
   12,000,000 bytes. The first digest identifies the file you selected.
   Khipu strips metadata and repacks the samples for submission.
2. Choose one to four distinct model and effort combinations. Give them the
   same optional question. Decide whether to keep each account in private
   Memory. Review the destinations, permission for possible voices and quota,
   then send the passes. This control works independently of the Run button.
3. Each pass starts fresh. Khipu sends the same samples and question, keeping
   earlier answers out of later requests. It checks the submitted audio
   digests against one another. Failure stops the sequence. Completed passes
   can still count toward usage. Stay on the page during listening. Transient
   reports clear after 30 seconds. Saving an account keeps the report and
   provenance without storing this WAV.
4. In **Memory**, select **Include** on records in the order to cite them.
   For example, select an Oída record, then a Codex record from the same
   excerpt. Check the records and their order under **Ask about listening
   accounts**. Choose a reader and ask where the accounts differ in timing
   or which features only one listener described. Review the text grant.
   **Compare accounts** accepts two to nine records. **Ask reader** accepts
   one to nine.
5. Follow the answer's citation links back to the accounts. Khipu checks the
   current record digests and access before using the evidence. The reader
   sees permitted machine accounts and the question. It receives no audio
   and cannot initiate actions. Agreement is evidence about the accounts
   alone. Check excerpt identity before comparing listeners in research.

## Mix roles in a run

**Quick Setup** uses the configured Oída listener. Choose provider, model
and effort separately for each direct text stage. For example, choose local
MOSS for listening, an available Codex model for inquiry and an Antigravity
model for decisions. The roles can be reversed or used independently.
Selecting a direct role leaves the owner defaults in place.

- **Inquiry** uses the current account or permitted related accounts. Leave
  links, paths and identifying details out of the question. With routing off,
  an inquiry follows the configured listening passes. With routing on, the
  router must select a reasoning move for the inquiry to run.
- **Decision** can propose one of Khipu's offered moves or abstain. Set time,
  output, step and re-listening limits. Khipu validates moves before acting.
  A direct failure stops the stage. It cannot silently switch providers.
- Review the selected source, destinations and text permissions. A new source
  or a change of direct model or effort needs another grant. Direct text
  does not enable raw audio. Review any other external routes separately.
  **Run** opens a final review before starting work with direct text. A
  confirmed run can act on an admitted move, including re-listening.

Use **Edit inquiry and decision** on a step in **Chain**, **Loop** or **Swarm**
to change its roles. Editing a loop creates independent steps. Select a
material again to follow the current chain or Quick Setup. Review the cycles
and every destination before starting. Run and chain presets can retain
source permissions. Browser drafts and configuration snapshots omit grants.

## Sessions and schedules

In **Sessions**, choose a listening preset and enable recursion. The direct
recursive decider makes choices between windows. Choose its effort, limits
and context, authorize the text, then **Read the order**. Review the preview
before saving or queuing. A saved order retains the settings. A stop or
abstention ends direct recursion. The compact remote order form does not
issue this permission.

For **Snapshots and agenda**, save a snapshot with the intended run target
selected. Choose it in Agenda. A separate grant permits the displayed
direct roles at each scheduled occurrence. Khipu checks the exact snapshot
revision, digest and target and grants only the selected steps. Use persistent
sources with local audio, no web access and no external fallback. Source
rights and admission limits still apply at execution. Disable or delete the
schedule to stop future occurrences. A loaded snapshot alone gives no consent.

## Check what happened

**Monitoring** and **History → Executions** show the station allowance and
recent workspace operations. Look up an older operation by ID. Compare the
requested deployment and effort with the reported model, usage and status.
Open a receipt to inspect the submitted WAV digest, follow a saved record or
reopen an authorized text answer. Text answers remain private to the workspace.
Changing or withdrawing evidence can prevent reopening the answer. **Observatory**
shows model attribution for recorded reasoning and decision steps.

The displayed balances apply across workspaces on this station. Providers can
impose further limits, charge quota and retain submissions. Request cancellation
from a pending receipt. If submission is unconfirmed, leave the reservation in
place and check the existing operation before considering more work. See
[limits and recovery](contracts/control/README.md#direct-harness-limits-and-recovery)
and [direct inquiry and routing](direct-reasoning.md) for the underlying checks.
