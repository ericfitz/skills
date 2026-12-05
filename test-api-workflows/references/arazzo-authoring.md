# Arazzo 1.0 authoring reference

One page: the document shapes the `arazzo` skill emits, and the doctrine for
mapping journeys onto them. Normative source: https://spec.openapis.org/arazzo/v1.0.1.html

## Document skeleton

```yaml
arazzo: 1.0.1
info:
  title: <project> workflows
  summary: <one line saying what these workflows cover>
  description: <where the workflows came from and which API they exercise>
  version: 1.0.0
sourceDescriptions:
  - name: api                    # referenced by operation bindings
    url: api/openapi.yaml        # relative path to the OpenAPI spec
    type: openapi
workflows:
  - workflowId: place-order
    summary: Place an order
    description: <journey narrative>
    dependsOn: [register-account]     # workflow-level prerequisites
    inputs:                           # JSON Schema for runtime inputs
      type: object
      properties:
        apiKey: { type: string }
    steps: [...]
    outputs:
      orderId: $steps.create-order.outputs.orderId
```

## Step shape

```yaml
- stepId: create-order
  description: Create the order from the cart   # required: the linter warns without it
  operationId: createOrder          # must exist in the source description
  # or, when the spec has no operationIds:
  # operationPath: '{$sourceDescriptions.api.url}#/paths/~1orders/post'
  parameters:
    - name: X-Api-Key               # a header the operation declares as a parameter
      in: header
      value: $inputs.apiKey
  requestBody:
    contentType: application/json
    payload:
      cartId: $steps.build-cart.outputs.cartId
  successCriteria:
    - condition: $statusCode == 201
  outputs:
    orderId: $response.body#/id
```

## Runtime expressions

| Expression | Meaning |
|---|---|
| `$statusCode` | HTTP status of the current step's response |
| `$response.body#/ptr` | JSON Pointer into the response body |
| `$steps.<stepId>.outputs.<name>` | a prior step's declared output |
| `$inputs.<name>` | a workflow input |
| `$sourceDescriptions.<name>.url` | a source description's URL (for operationPath) |

## Authentication

Arazzo 1.0 has no auth construct, so a credential travels like any other
header: a step parameter fed from a workflow input, never a literal value.
Which header depends on how the OpenAPI spec models auth for the step's
operation.

**The operation declares the header as a parameter.** Pass it as "Step shape"
shows. Nothing else is needed.

**The spec models auth through `components.securitySchemes`.** The header is
then not a parameter of the operation (OpenAPI ignores a header parameter
named `Authorization`), but the step still has to send it. Find the
operation's effective security: its own `security` when it has one
(`security: []` means none), otherwise the document's top-level `security`.
For each scheme it names:

| Scheme in `components.securitySchemes` | Step parameter |
|---|---|
| `type: http`, `scheme: bearer` | `Authorization`, `in: header`, `value: 'Bearer {$inputs.token}'` |
| `type: http`, `scheme: basic` | `Authorization`, `in: header`, `value: 'Basic {$inputs.basicCredentials}'` (the base64 `user:password` pair) |
| `type: oauth2`, `type: openIdConnect` | `Authorization`, `in: header`, `value: 'Bearer {$inputs.token}'` (RFC 6750: the access token travels as a bearer token) |
| `type: apiKey`, `in: header` | the scheme's `name`, `in: header`, `value: $inputs.apiKey` |
| anything else (`apiKey` in query or cookie, `mutualTLS`, `http` with another scheme such as `digest`, an unrecognized type) | not mapped: raise it at the gate |

When the operation offers alternative schemes, pick one mapped scheme and name
it at the gate. An operation with no effective security gets no credential
parameter.

```yaml
inputs:
  type: object
  properties:
    token: { type: string }
steps:
  - stepId: create-order
    description: Create the order from the cart
    operationId: createOrder          # secured by the bearerAuth scheme
    parameters:
      - name: Authorization
        in: header
        value: 'Bearer {$inputs.token}'
```

### Known lint noise

`vacuum` checks every step parameter against the parameters its target
operation declares. A scheme-backed header is not one of them, so every step
that sends it draws one `arazzo-parameter` error:

    parameter "authorization" in header is not declared by the target operation

That is expected and is not a defect in the document. The skill's Validation
step runs `scripts/arazzo_lint.py`, which counts these findings per scheme as
known noise and treats every other finding, at any severity, as a real one. A
finding is known noise only when all of these hold:

- its rule is `arazzo-parameter` and its message is the one above, for a
  header;
- its `source`, when present, names this Arazzo document;
- it points at an `in: header` step parameter of this document;
- the document has exactly one source description, whose `type` is `openapi`
  or absent, and whose `url` is a local path (relative to the Arazzo
  document) to the same file as the OpenAPI spec given to the script (a
  remote `http(s)` url or a different file skips classification, every
  finding is then reported as real, and `notes[]` says why); a qualified
  `operationId` or `operationPath` names that source description; and the
  step's operation resolves to one operation in the OpenAPI spec;
- the header is the one a scheme in that operation's effective security
  travels in, by the table above (header names compare case-insensitively).

Only inline step-level header parameters classify. Workflow-level
`parameters` and `reference:` forms come out as real findings, so emit auth
headers inline on each step.

So an `Authorization` header on an operation with `security: []`, a credential
header for a scheme the operation does not use, and any undeclared header that
carries no credential are all reported as real findings.

## Mapping doctrine (journeys → workflows)

- One workflow per kept, confirmed journey; a journey whose `status` is
  `trimmed` is skipped. `workflowId` = journey `id` sanitized
  to `[A-Za-z0-9_\-]+`; `dependsOn` = the journey's `depends_on` edges.
- Decompose the narrative into calls; bind every step to a real operation.
  `operationId` preferred; `operationPath` only when the spec declares no ids.
  Give every step a non-empty `description`.
- Chain state explicitly: anything a later step needs (created id, token,
  cursor) becomes an `outputs` entry on the producing step and a runtime
  expression on the consumer. Do not restate literals the API returns.
- `successCriteria` defaults to the 2xx the spec declares for the operation
  (`$statusCode == 201` for a create, etc.); add body conditions only when
  the journey's observable outcome demands them.
- Journeys with no bindable operation (CLI/UI actors) are flagged and
  skipped at the gate — never force-mapped, never fabricated.

### Worked example

Journey (from the journeys doc contract):

```json
{ "id": "checkout", "name": "Check out the cart", "actor": "shopper",
  "narrative": "A shopper with a full cart pays and receives an order id.",
  "persona_id": "P1", "status": "kept",
  "entry_point": "POST /orders", "depends_on": ["build-cart"], "rank": 1 }
```

Becomes:

```yaml
- workflowId: checkout
  summary: Check out the cart
  description: A shopper with a full cart pays and receives an order id.
  dependsOn: [build-cart]
  steps:
    - stepId: create-order
      description: Create the order from the cart
      operationId: createOrder
      requestBody:
        contentType: application/json
        payload:
          cartId: $steps.build-cart.outputs.cartId
      successCriteria:
        - condition: $statusCode == 201
      outputs:
        orderId: $response.body#/id
  outputs:
    orderId: $steps.create-order.outputs.orderId
```
