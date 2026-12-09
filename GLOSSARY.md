# Software factory

The software factory changes a **Target repository** so that an **Issue** on that repository is satisfied.

## Language

**Target repository**:
The git repository whose code is changed.
_Avoid_: other repo, task repo, source repository

**Issue**:
A request, recorded on a **Target repository**, for a change to that repository.
The request is the issue's title together with its body.
_Avoid_: ticket

**Task**:
The work of satisfying one **Issue**.
Its words are that **Issue**'s title and body.
_Avoid_: job, prompt

**Bug**:
An **Issue** reporting that the **Target repository** already behaves wrongly.
_Avoid_: defect, fault
