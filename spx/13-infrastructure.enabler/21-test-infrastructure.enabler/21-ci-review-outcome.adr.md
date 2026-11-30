# CI Review Outcome

CONSTRAINS the CI review check of each pull request of this repository
TO a job of `.github/workflows/product-tree-review.yml` that runs after the caller job of the reusable review workflow ends with success or failure, and, when the reusable workflow's review job ran, fails unless the pull request holds a review outcome for the head that review run inspected
SO THAT a review run that posts nothing fails its check and prompts a rerun, in place of a green check the merge gate waits behind

## Verification

### Test.Compliance: review outcome

- outcome-check-job: ALWAYS: `.github/workflows/product-tree-review.yml` holds a job that needs the caller job `product-tree-review`, runs when that caller job ends with success or failure, reads the reusable workflow's review job through the Actions API, and, when that review job ran, fails when the pull request holds no PR-level comment and no formal review by the identity the review job posts with, created at or after that review job's start, for the head that review run inspected.
- outcome-check-skipped-review: ALWAYS: the outcome-check job requires no outcome and passes when the reusable workflow's review job, which it reads through the Actions API, is skipped, so a review skipped because the pull request modifies the review workflow itself reaches the mention-triggered review, as before.
- outcome-check-unsoftened: NEVER: the outcome-check job carries `continue-on-error`, or a job-level `if:` beyond the one that runs it on a caller job `product-tree-review` that ends with success or failure.
