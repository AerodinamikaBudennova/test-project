# HintWise examples

## Successful requests

These three illustrative `POST /process` requests each return `200 OK` with a hint and request metadata.

| Example | What the hint helps the student do |
|---|---|
| [Algebra](01-algebra.json) | Choose an operation to isolate a variable |
| [Biology](02-biology.json) | Connect light to sugar production in plants |
| [Geometry](03-geometry.json) | Relate a triangle’s area to a parallelogram’s area |

## Failure cases

These responses were captured through FastAPI's test client. The provider failures were simulated, so sending the same valid messages to a live provider may succeed.

| Example | HTTP status | What happened |
|---|---|---|
| [Empty message](04-empty-input.json) | 422 | Input validation rejected the empty string before calling the provider. |
| [Invalid provider output](05-invalid-output.json) | 502 | The provider returned `{}` without the required `hint` field. |
| [Provider timeout](06-timeout.json) | 504 | The provider read timed out before the five-second wait ended. |

## Slow response

The [slow generation example](07-slow-response.json) shows a simulated provider that takes longer than five seconds and eventually succeeds.

1. `POST /process` returns `202 Accepted` after five seconds. Generation continues in the background.
2. The client waits three seconds as directed by `Retry-After`, then sends a GET request to the URL in `Location`. The status is still `processing`.
3. After another three seconds, the same GET returns `completed` with the hint. Both polls reuse the original correlation ID.

## Prompt review

The [review trace](review-trace.json) documents a separate simulated prompt review.
