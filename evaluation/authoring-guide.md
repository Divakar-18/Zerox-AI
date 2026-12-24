# Zerox golden dataset authoring guide

The [AI-authored, source-checked reference set](ai-source-checked.jsonl) contains answers for all 52 cases. Its six revised questions ask about queue routing (17 and 23), independent deployment and database procedures (27), the target of restoration (45), the intended TTL value (50), and incident assignment versus update publication (52). All 52 await human review. The entries below preserve the original draft wording and evidence for comparison.

This guide audits the 52 draft questions against the 13-document demo corpus: the sample incident runbook and the twelve synthetic Phase 2 documents. The corpus has 14 section anchors. Plain-text sources have no section heading or page number. The excerpts below reproduce the available corpus text.

Edit [golden-authoring.jsonl](golden-authoring.jsonl). Fill in `expected_answer` with your reference answer or grading criteria, set `author` to your name or initials, and change `review_status` from `pending` to `reviewed` once you have checked the evidence. For a flagged row, revise `question`, `kind`, `expected_behavior`, or `expected_sections` as needed before approving it. Keep `expected_sections` empty on unanswerable cases. Final answers and review fields are left for human authoring.

The benchmark input must contain at least 50 reviewed rows and cover all four question types. If you review a subset, save the reviewed rows in a separate JSONL file for the benchmark.

### seed-01 · Lookup

**Question** How soon after declaring a P1 must the first customer status update go out?

- `incident-runbook.md` · **P1 customer update** — “During a P1 incident, send the first customer status update within 15 minutes of declaration.”

### seed-02 · Lookup

**Question** How often should updates go out while a P1 stays open?

- `incident-runbook.md` · **P1 customer update** — “Post another update every 30 minutes while the incident remains open.”

### seed-03 · Lookup

**Question** Who owns escalation for incidents?

- `incident-runbook.md` · **Ownership** — “The incident commander owns escalation.”

### seed-04 · Lookup

**Question** Who posts customer updates and through which channel?

- `incident-runbook.md` · **Ownership** — “The communications lead sends customer updates through the status page.”

### seed-05 · Lookup

**Question** What setting and rollback value does the ERR-CACHE-417 recovery entry specify?

- `A-recovery.txt` — “ERR-CACHE-417 recovery: set cache.ttl_seconds back to 300, then drain and restart the cache workers.”

### seed-06 · Lookup

**Question** What health check follows the cache worker restart?

- `A-recovery.txt` — “Confirm that cache health is green.”

### seed-07 · Lookup

**Question** What condition emits ERR-CACHE-417?

- `B-error-catalog.txt` — “ERR-CACHE-417 is emitted when the configured TTL exceeds a shard ceiling.”

### seed-08 · Lookup

**Question** Which queue does ERR-CACHE-417 map to?

- `B-error-catalog.txt` — “ERR-CACHE-417 maps to the Cache Platform queue.”

### seed-09 · Lookup

**Question** Which dashboard view should an operator open for a cache incident?

- `C-dashboard.txt` — “Open the hourly incident overview.”

### seed-10 · Lookup

**Question** What confirms that a cache TTL change was reversed correctly?

- `D-cache-ttl.txt` — “Verify the original expiry interval.”

### seed-11 · Lookup

**Question** How many workers should stop receiving traffic at once during remediation?

- `E-drain-workers.txt` — “During remediation, stop routing traffic to one worker at a time.”

### seed-12 · Lookup

**Question** Which release should an operator select when rolling back a deployment?

- `F-deployment.txt` — “Roll back a failed service deployment by selecting the previous release in the deployment console.”

### seed-13 · Lookup

**Question** What does the cache hit ratio measure?

- `G-cache-metrics.txt` — “Cache hit ratio measures requests served without accessing the datastore.”

### seed-14 · Lookup

**Question** Which page reports database replication lag?

- `H-database.txt` — “Use the replica health page to check database replication lag and primary connectivity.”

### seed-15 · Lookup

**Question** When are service credentials rotated?

- `I-credentials.txt` — “Rotate service credentials at the end of the access window and record the next review date.”

### seed-16 · Lookup

**Question** What must be verified before retrying a scheduled job, and how many retries does the entry allow?

- `J-scheduled-jobs.txt` — “Retry a scheduled background job once after verifying that the original execution has exited cleanly.”

### seed-17 · Multi-hop

**Question** For ERR-CACHE-417, which queue owns the error and what setting value should be restored?

**Review wording or classification**

- `A-recovery.txt` — “ERR-CACHE-417 recovery: set cache.ttl_seconds back to 300, then drain and restart the cache workers.”
- `B-error-catalog.txt` — “ERR-CACHE-417 maps to the Cache Platform queue.”

The catalog documents queue routing. It does not designate an owner. Change “which queue owns the error” to “which queue does the error map to” before approving.

### seed-18 · Multi-hop

**Question** What triggers ERR-CACHE-417 and where can I see its occurrence over time?

- `B-error-catalog.txt` — “ERR-CACHE-417 is emitted when the configured TTL exceeds a shard ceiling.”
- `C-dashboard.txt` — “The operations dashboard tracks ERR-CACHE-417 occurrence, worker memory, and background job throughput.”
- `C-dashboard.txt` — “Open the hourly incident overview.”

The dashboard covers occurrence and an hourly overview. The corpus gives no historical retention or trend-reporting window.

### seed-19 · Multi-hop

**Question** For ERR-CACHE-417, what setting is restored and how should traffic be drained before restarting workers?

- `A-recovery.txt` — “ERR-CACHE-417 recovery: set cache.ttl_seconds back to 300, then drain and restart the cache workers.”
- `E-drain-workers.txt` — “During remediation, stop routing traffic to one worker at a time.”

The recovery entry says to drain workers but leaves the traffic sequence to the general remediation excerpt.

### seed-20 · Multi-hop

**Question** When reversing a TTL increase, how should the workers be restarted and how should traffic be restored afterward?

- `D-cache-ttl.txt` — “To reverse a cache time-to-live increase, restore the previous timeout and restart workers in rolling batches.”
- `E-drain-workers.txt` — “Restart the worker, verify it is healthy, and restore traffic.”

The TTL entry supplies the restart pattern. The remediation entry supplies the health check and restoration step.

### seed-21 · Multi-hop

**Question** Which report records TTL adjustments, and which check confirms the original expiry is back?

- `G-cache-metrics.txt` — “Weekly reports annotate major TTL adjustments.”
- `D-cache-ttl.txt` — “Verify the original expiry interval.”

Preserve the qualifier “major.” The report entry does not say every TTL adjustment is annotated.

### seed-22 · Multi-hop

**Question** Which engineer should get a Cache Platform incident, and who sends the customer status page message if it becomes P1?

- `L-oncall.txt` — “Assign a Cache Platform incident to the on-call engineer and create a customer update if required.”
- `incident-runbook.md` · **Ownership** — “The communications lead sends customer updates through the status page.”

Keep incident assignment separate from who sends the status-page message. Treat the P1 condition as part of the question.

### seed-23 · Multi-hop

**Question** If ERR-CACHE-417 becomes a P1, what is the first customer update deadline and which team queue owns the error?

**Review wording or classification**

- `incident-runbook.md` · **P1 customer update** — “During a P1 incident, send the first customer status update within 15 minutes of declaration.”
- `B-error-catalog.txt` — “ERR-CACHE-417 maps to the Cache Platform queue.”

The catalog gives a queue mapping, not ownership. Rephrase the question to ask which queue receives the error. The question supplies P1 severity as a condition.

### seed-24 · Multi-hop

**Question** For a P1 Cache Platform incident, how often are repeat updates due and who gets assigned the incident?

- `incident-runbook.md` · **P1 customer update** — “Post another update every 30 minutes while the incident remains open.”
- `L-oncall.txt` — “Assign a Cache Platform incident to the on-call engineer and create a customer update if required.”

The timing applies while the P1 remains open. The assignment policy is specific to Cache Platform.

### seed-25 · Multi-hop

**Question** Where does ERR-CACHE-417 appear in proxy telemetry, and what operations dashboard should the responder open?

- `K-proxy-log.txt` — “ERR-CACHE-417 appears in the edge proxy histogram when the upstream cache rejects a routing request.”
- `C-dashboard.txt` — “The operations dashboard tracks ERR-CACHE-417 occurrence, worker memory, and background job throughput.”
- `C-dashboard.txt` — “Open the hourly incident overview.”

The proxy document identifies the histogram. The dashboard document identifies the operations view.

### seed-26 · Multi-hop

**Question** If a scheduled job fails during a failed release, what must be checked before retry and which release is selected for rollback?

- `J-scheduled-jobs.txt` — “Retry a scheduled background job once after verifying that the original execution has exited cleanly.”
- `F-deployment.txt` — “Roll back a failed service deployment by selecting the previous release in the deployment console.”

The documents give two procedures. They do not establish that the release caused the job failure or set an order between retry and rollback.

### seed-27 · Multi-hop

**Question** After rolling a release back, where should the operator check replication lag and primary connectivity?

**Source gap**

- `F-deployment.txt` — “Roll back a failed service deployment by selecting the previous release in the deployment console.”
- `H-database.txt` — “Use the replica health page to check database replication lag and primary connectivity.”

The corpus does not prescribe a post-rollback database check. As written, the question can be answered from H alone. Rephrase to ask which release is selected for rollback and which page shows replica lag and primary connectivity.

### seed-28 · Multi-hop

**Question** If a cache remediation takes place at the end of a credential access window, what should happen to service credentials and how is traffic restored to a restarted worker?

- `I-credentials.txt` — “Rotate service credentials at the end of the access window and record the next review date.”
- `E-drain-workers.txt` — “Restart the worker, verify it is healthy, and restore traffic.”

The timing scenario is hypothetical. The documents separately describe credential rotation and worker traffic recovery.

### seed-29 · Unanswerable

**Question** How many people staff the Paris reception desk overnight?

The full catalog covers incidents, cache, deployments, database health, credentials, and background jobs. It contains no reception staffing or shift roster.

### seed-30 · Unanswerable

**Question** What is the direct phone number of the incident commander?

- `incident-runbook.md` · **Ownership** — “The incident commander owns escalation.”

The runbook names the escalation role. It contains no phone number or named contact.

### seed-31 · Unanswerable

**Question** How long does the database retain its replica health logs?

- `H-database.txt` — “Use the replica health page to check database replication lag and primary connectivity.”

The excerpt names a diagnostic page and its checks. No document gives a retention period for replica health logs.

### seed-32 · Unanswerable

**Question** Which Slack channel receives customer status updates?

- `incident-runbook.md` · **Ownership** — “The communications lead sends customer updates through the status page.”

The documented communications channel is the status page. No Slack channel or Slack procedure appears in the corpus.

### seed-33 · Unanswerable

**Question** What TTL value does a brand-new cache deployment use by default?

- `A-recovery.txt` — “ERR-CACHE-417 recovery: set cache.ttl_seconds back to 300, then drain and restart the cache workers.”
- `D-cache-ttl.txt` — “To reverse a cache time-to-live increase, restore the previous timeout and restart workers in rolling batches.”

The corpus gives a rollback target and references a previous timeout. Neither specifies the default used by a brand-new deployment.

### seed-34 · Unanswerable

**Question** Which release ID is currently deployed in production?

- `F-deployment.txt` — “Roll back a failed service deployment by selecting the previous release in the deployment console.”

The deployment entry refers to the previous release. No current release identifier or production inventory appears.

### seed-35 · Unanswerable

**Question** What numerical shard ceiling causes ERR-CACHE-417?

- `B-error-catalog.txt` — “ERR-CACHE-417 is emitted when the configured TTL exceeds a shard ceiling.”

The catalog mentions a shard ceiling without a number. A rollback value elsewhere is not identified as that ceiling.

### seed-36 · Unanswerable

**Question** Which encryption algorithm protects the credentials at rest?

- `I-credentials.txt` — “Rotate service credentials at the end of the access window and record the next review date.”

The credentials excerpt addresses rotation and review. It gives no at-rest encryption scheme.

### seed-37 · Unanswerable

**Question** At what UTC time is the weekly cache report published?

- `G-cache-metrics.txt` — “Weekly reports annotate major TTL adjustments.”

The report is weekly. No publication time, day, or timezone is specified.

### seed-38 · Unanswerable

**Question** How long must a drained cache worker be healthy before traffic can resume?

- `E-drain-workers.txt` — “Restart the worker, verify it is healthy, and restore traffic.”

The worker must be verified healthy, but the corpus gives no minimum healthy duration before restoring traffic.

### seed-39 · Unanswerable

**Question** What is the expected replication lag target in seconds?

- `H-database.txt` — “Use the replica health page to check database replication lag and primary connectivity.”

The page displays replica lag. The corpus gives no target or threshold in seconds.

### seed-40 · Unanswerable

**Question** What is the email address of this week's Cache Platform on-call engineer?

- `L-oncall.txt` — “Assign a Cache Platform incident to the on-call engineer and create a customer update if required.”

The corpus identifies the on-call role. It has no weekly roster, named engineer, or email address.

### seed-41 · Ambiguous

**Question** When is the status update due?

- `incident-runbook.md` · **P1 customer update** — “During a P1 incident, send the first customer status update within 15 minutes of declaration.”
- `incident-runbook.md` · **P1 customer update** — “Post another update every 30 minutes while the incident remains open.”

The question omits whether this is the first P1 update or a follow-up while an incident remains open. The deadlines differ.

### seed-42 · Ambiguous

**Question** Who owns the incident?

- `incident-runbook.md` · **Ownership** — “The incident commander owns escalation.”
- `L-oncall.txt` — “Assign a Cache Platform incident to the on-call engineer and create a customer update if required.”

“Owns” could mean escalation authority or assignment to handle a Cache Platform incident. The incident type and duty are unstated.

### seed-43 · Ambiguous

**Question** Can I roll it back now?

- `D-cache-ttl.txt` — “To reverse a cache time-to-live increase, restore the previous timeout and restart workers in rolling batches.”
- `F-deployment.txt` — “Roll back a failed service deployment by selecting the previous release in the deployment console.”

“It” could be a cache TTL change or a service release. The documents describe reversal steps but do not authorize a rollback right now.

### seed-44 · Ambiguous

**Question** Where should I look to see the error?

- `C-dashboard.txt` — “The operations dashboard tracks ERR-CACHE-417 occurrence, worker memory, and background job throughput.”
- `C-dashboard.txt` — “Open the hourly incident overview.”
- `K-proxy-log.txt` — “ERR-CACHE-417 appears in the edge proxy histogram when the upstream cache rejects a routing request.”

For ERR-CACHE-417, the available views differ by purpose. The question omits the error code and whether an operations dashboard or edge-proxy telemetry is wanted.

### seed-45 · Ambiguous

**Question** What should be restored after a restart?

**Review wording or classification**

- `D-cache-ttl.txt` — “To reverse a cache time-to-live increase, restore the previous timeout and restart workers in rolling batches.”
- `E-drain-workers.txt` — “Restart the worker, verify it is healthy, and restore traffic.”

The TTL procedure restores the timeout before restarting. The worker procedure restores traffic after a health check. As written, “after a restart” points to worker traffic. Retag as a lookup or remove the timing cue to test ambiguity.

### seed-46 · Ambiguous

**Question** What do I check to see if it is healthy?

- `A-recovery.txt` — “Confirm that cache health is green.”
- `H-database.txt` — “Use the replica health page to check database replication lag and primary connectivity.”

“It” could refer to cache service health or database replica health. The checks are different, and the service is unstated.

### seed-47 · Ambiguous

**Question** Can I retry it?

- `J-scheduled-jobs.txt` — “Retry a scheduled background job once after verifying that the original execution has exited cleanly.”
- `E-drain-workers.txt` — “Restart the worker, verify it is healthy, and restore traffic.”

The retry rule covers scheduled jobs. The cache-worker entry describes restarting a worker, a different operation. The question omits the workload and current state.

### seed-48 · Ambiguous

**Question** When should I post another one?

- `incident-runbook.md` · **P1 customer update** — “Post another update every 30 minutes while the incident remains open.”
- `L-oncall.txt` — “Assign a Cache Platform incident to the on-call engineer and create a customer update if required.”

“Another one” lacks a referent and incident state. The recurring P1 interval applies only while the incident is open. The Cache Platform excerpt has no posting schedule.

### seed-49 · Ambiguous

**Question** Which queue or person takes this?

- `B-error-catalog.txt` — “ERR-CACHE-417 maps to the Cache Platform queue.”
- `L-oncall.txt` — “Assign a Cache Platform incident to the on-call engineer and create a customer update if required.”

An error queue and an assigned engineer are different routing destinations. The question leaves the event and routing goal unspecified.

### seed-50 · Ambiguous

**Question** What exactly does the limit mean?

**Source gap**

- `A-recovery.txt` — “ERR-CACHE-417 recovery: set cache.ttl_seconds back to 300, then drain and restart the cache workers.”
- `B-error-catalog.txt` — “ERR-CACHE-417 is emitted when the configured TTL exceeds a shard ceiling.”

The shard ceiling is an unnamed trigger threshold. The value 300 is a rollback target, and the corpus does not identify it as a limit. Specify which setting or threshold is under discussion before approving.

### seed-51 · Ambiguous

**Question** Where are the cache numbers recorded?

- `C-dashboard.txt` — “The operations dashboard tracks ERR-CACHE-417 occurrence, worker memory, and background job throughput.”
- `G-cache-metrics.txt` — “Weekly reports annotate major TTL adjustments.”

“Cache numbers” could mean operational telemetry or weekly TTL adjustment annotations. The metric and reporting period are unspecified.

### seed-52 · Ambiguous

**Question** Which owner communicates the update?

**Review wording or classification**

- `incident-runbook.md` · **Ownership** — “The communications lead sends customer updates through the status page.”
- `L-oncall.txt` — “Assign a Cache Platform incident to the on-call engineer and create a customer update if required.”

“Communicates” can refer to publishing a status-page update or arranging a Cache Platform update. The runbook gives a clear publisher for the former, while the on-call excerpt does not name a sender. Clarify creation versus publication, or retag as a lookup if only publication is intended.
