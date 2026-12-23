# Running the tools together at lower cost

How to decide which machines must run at every hour and which need not, where the local
model goes, and what a test of the whole platform costs on a cloud account. Written on
22 December 2026. **Nothing here is automated**: the repository starts and stops no machine
and deletes nothing. This is the reasoning to follow when an environment is sized, and the
list of what to ask the people who hold the cloud account.

What is measured and what is not is said each time. Only the lab has been measured so far.
The figures for a real environment are filled in during its rollout.

## 1. Two groups of tools

A machine in a cloud is paid for by the hour it runs. A machine that is stopped costs only
its disk. So the first question for every tool is who needs it, and when.

| Group | Tools | Why |
|---|---|---|
| **Needed at any hour** | Zammad (customers write when they write), its mail; Mattermost (people are told of incidents there); GitLab, if anybody may have to ship a fix at night | Somebody outside working hours is stopped by their absence |
| **Needed while people work** | The local model; pipeline runners beyond one small one; later the scanners and their server (SonarQube), build caches, test machines | They serve work that a person started. Nobody waits for them at night |
| **To decide per company** | Nextcloud, OpenProject | Read at odd hours by some companies, never by others. Look at their access logs for a month before deciding |

This table is a proposal. Confirm it against how the company really works before any
machine is put on a schedule: one support contract that promises an answer at night moves
a tool from the second group to the first.

## 2. Rules that keep a stopped machine harmless

1. **A check that can stop a merge request never depends on a machine that may be off.**
   `merge-request-checks`, `approval-gate` and `spec-checks` need GitLab and one runner,
   nothing else. Keep it that way for every gate added later: a scanner that blocks must run
   inside the job, not call a server that sleeps.
2. **An advisory job says so and passes when its tool is away.** The `spec-review` job
   already does this: when the model does not answer, the log says the review was not done
   and that nothing is wrong with the merge request, and the job ends with a warning. A
   merge request at night gets no advice; it is not held.
3. **One shared model for every advisory job.** Its address and name are settings
   (`policy.review_model` in the platform file). Jobs that will only ever run in the day
   (reviews of specifications, later reviews of code) share one model server that runs in
   the day. A job that must have a model at night would need its own, always on; none exists.
4. **A tool that is stopped at night gets a machine of its own.** Stopping a machine stops
   everything on it. The model and the extra runners go together on one machine; the tools
   of the first group never share it.
5. **Start before the first person, not when the first job fails.** A model server needs a
   minute or two before it answers, and its first answer loads the model (about 4 seconds
   for 3.4 GB on the lab). The schedule starts it half an hour before work begins.

## 3. What each tool takes

Measured on the lab (one machine, 4 processors, 16 GB, all five applications idle after a
full run, 22 December 2026):

| What | Memory |
|---|---|
| GitLab, Nextcloud, Mattermost, OpenProject, Zammad with search, the test mail server, one runner | 9.0 GB in use, 7.1 GB available |
| The model `qwen3.5:4b` while it answers | 3.2 GB more; given back five minutes after the last question |

Not measured: each application on its own, and all of them under the load of real users.
The lab has no real users. Before sizing a real environment, read `free -m` and
`docker stats --no-stream` on it during a working day.

For the model, the machine decides the model and not the other way round:
`configuration/roles/ollama/README.md` says how to read the machine, which model to try and
how to measure it on 22 pairs of rules with a known answer.

## 4. With or without a GPU

For comparing rule statements, a model of 4 to 9 billion parameters on processors alone is
enough: on the lab's 4 processors `qwen3.5:4b` missed no contradiction in 22 pairs, at 23
seconds a pair. A GPU makes the same answer arrive several times faster, which matters only
when a person waits for it.

A larger model (27 billion parameters and up) is too slow on processors to be useful. If a
model is later asked to review code, that is the moment to ask for one GPU.

List prices seen on the web on 22 December 2026, on demand, in a United States region.
They differ by region and change; use the provider's calculator before budgeting.

| Machine | What it has | An hour | A month, always on | A month, 10 hours on working days |
|---|---|---|---|---|
| GCP `e2-standard-8` | 8 processors, 32 GB | $0.27 | about $196 | about $59 |
| GCP `c4-standard-8` | 8 faster processors, 30 GB | $0.40 | about $289 | about $87 |
| GCP `g2-standard-8` | 8 processors, 32 GB, one L4 GPU (24 GB) | $0.85 | about $623 | about $188 |

So a small GPU machine costs about three times a processor-only machine of the same size,
and running either only in working hours (about 220 of a month's 730 hours) costs less than
a third of running it always. A GPU also needs a quota that the holder of the cloud account
must ask for.

## 5. What to ask the holder of the cloud account

The repository changes no firewall, no address and no schedule in a cloud. Ask for:

- a machine for the model and the extra runners, separate from the tools of the first group,
  reachable on the private network only, with the model's port open to the machines that
  run pipeline jobs and to nothing else (the model server has no sign-in);
- a start and stop schedule on that machine (GCP: an instance schedule; AWS: Instance
  Scheduler or EventBridge; Azure: start/stop automation), with the hours and the time zone;
- a budget alert on the project, so a machine left running is noticed in days, not at the
  end of the month.

## 6. Trying the whole platform on a cloud account, then deleting it

The lab is one machine with 4 processors, 16 GB and an 80 GB disk. The same machine in a
cloud, at the sizes `environments/sizing.yml` calls `large`:

| Cloud | Machine | An hour (list price, 22 December 2026) | A full day |
|---|---|---|---|
| GCP | `e2-standard-4` | about $0.13 | about $3.20 |
| AWS | `m6i.xlarge` | $0.19 | about $4.60 |
| Azure | `Standard_D4s_v5` | not looked up; expect close to the AWS figure | |

A build from a clean machine and a full proof take about two hours, so one complete test
costs well under a dollar of machine time, plus a few cents for the disk. A week of
evenings stays within a few dollars. The credit that each provider gives a new account
covers this many times over (at the time of writing: GCP $300 for 90 days, AWS up to $200,
Azure $200 for 30 days; teaching programmes differ, ask the university).

What costs money after the test, if it is forgotten: the machine if it is only stopped and
not deleted (its disk is still billed), a reserved public address, snapshots and images.

Delete by hand, and make that easy before creating anything:

- put everything for the test in one container that can be deleted whole: a project on GCP,
  a resource group on Azure; on AWS, tag every resource with the same tag and list by it;
- afterwards delete that project or resource group, or on AWS the instance, its volume, its
  address and its security group, and look at the billing page the next day for anything
  still counting.

**Not built.** The lab is described for Hyper-V only (`environments/hyperv/lab`). The
OpenTofu stacks for GCP, AWS and Azure are written but have never created a machine
(`README.md`, status table). A single-machine lab on a cloud account needs its own topology
and a first run; until then this section is an estimate, not a procedure.
