# Keep the factory and add a runner

The factory is large because the workflow, the checkout, the test run, and the review already live there.
The missing piece is a runner that feeds that factory one **Issue** at a time.
The factory stays.
Python is removed only after the runner works, and only when the runner never needs it.

## Considered options

Shrinking or rewriting the factory before adding issue intake was rejected.
The queue is the gap.
Deleting code first would risk removing behavior the runner still needs.
