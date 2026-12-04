# Confirmed journeys

These journeys were confirmed by a human.

| Id | Name |
|---|---|
| J1 | Create an order |
| J2 | Cancel an order |
| J4 | Settle shipped orders |

```json
{
  "contract_version": "1.1.0",
  "personas": {
    "contract_version": "1.0.0",
    "personas": [
      {
        "id": "P1",
        "name": "Customer",
        "kind": "human",
        "description": "A signed-in shopper who places and manages their own orders through the public HTTP API.",
        "use_cases": [
          {
            "summary": "Place an order",
            "evidence": [
              "README.md:22",
              "internal/http/routes.go:40"
            ]
          },
          {
            "summary": "Cancel an order they placed",
            "evidence": [
              "docs/prd-cancellations.md:14"
            ]
          }
        ],
        "evidence": [
          "internal/authz/roles.go:12",
          "README.md:22"
        ],
        "roles": [
          "customer"
        ],
        "authentication": "session cookie"
      },
      {
        "id": "P2",
        "name": "Support agent",
        "kind": "human",
        "description": "A staff member who acts on a customer's orders from the admin console.",
        "use_cases": [
          {
            "summary": "Cancel an order on a customer's behalf",
            "evidence": [
              "internal/http/admin_routes.go:18"
            ]
          }
        ],
        "evidence": [
          "internal/authz/roles.go:13",
          "internal/http/admin_routes.go:9"
        ],
        "roles": [
          "support"
        ],
        "authentication": "single sign-on session"
      },
      {
        "id": "P3",
        "name": "Settlement job",
        "kind": "automation",
        "description": "A nightly scheduled job that settles shipped orders using a service account.",
        "use_cases": [
          {
            "summary": "Settle the orders shipped that day",
            "evidence": [
              "deploy/cronjob-settle.yaml:7"
            ]
          }
        ],
        "evidence": [
          "deploy/cronjob-settle.yaml:7",
          "deploy/serviceaccount-settle.yaml:3"
        ],
        "roles": [
          "svc-settlement"
        ],
        "authentication": "service account token"
      },
      {
        "id": "P4",
        "name": "Partner integration",
        "kind": "automation",
        "description": "An external system that would create orders through the API with an API key.",
        "use_cases": [
          {
            "summary": "Create orders in bulk",
            "evidence": []
          }
        ],
        "evidence": [],
        "roles": [],
        "authentication": null
      }
    ],
    "assumptions": [
      {
        "claim": "A partner integration creates orders with an API key.",
        "why_unconfirmed": "An API-key header is parsed at internal/http/middleware.go:31, but no document or key-issuing code names who holds a key.",
        "persona_ids": [
          "P4"
        ]
      }
    ],
    "sources_read": [
      "D1",
      "README.md",
      "internal/authz/roles.go",
      "internal/http/admin_routes.go",
      "deploy/cronjob-settle.yaml"
    ]
  },
  "candidates": [
    {
      "id": "J1",
      "name": "Create an order",
      "actor": "Customer",
      "persona_id": "P1",
      "narrative": "A signed-in customer adds items and places an order, receiving an order id.",
      "entry_point": "POST /orders",
      "evidence": [
        "README.md:22",
        "internal/http/routes.go:40"
      ],
      "business_criticality": "critical",
      "rank": 1,
      "rationale": "Named as the primary flow in the README and the only revenue path.",
      "depends_on": [],
      "status": "kept",
      "trim_reason": null
    },
    {
      "id": "J2",
      "name": "Cancel an order",
      "actor": "Customer",
      "persona_id": "P1",
      "narrative": "A customer cancels an order they placed and the order becomes cancelled.",
      "entry_point": "POST /orders/{id}/cancel",
      "evidence": [
        "internal/http/routes.go:52"
      ],
      "business_criticality": "high",
      "rank": 2,
      "rationale": "Second most referenced flow in docs; depends on an order existing.",
      "depends_on": [
        "J1"
      ],
      "status": "kept",
      "trim_reason": null
    },
    {
      "id": "J4",
      "name": "Settle shipped orders",
      "actor": "Settlement job",
      "persona_id": "P3",
      "narrative": "The nightly job settles the orders shipped that day and records the settlement.",
      "entry_point": "POST /settlements",
      "evidence": [
        "deploy/cronjob-settle.yaml:7"
      ],
      "business_criticality": "medium",
      "rank": 4,
      "rationale": "Runs unattended every night; a failure delays payouts but does not block customers.",
      "depends_on": [
        "J1"
      ],
      "status": "kept",
      "trim_reason": null
    }
  ],
  "clusters": [
    {
      "id": "C1",
      "name": "Order lifecycle",
      "description": "Placing an order and ending it.",
      "journey_ids": [
        "J1",
        "J2"
      ],
      "rationale": "All three act on the order resource under the /orders route prefix.",
      "evidence": [
        "internal/http/routes.go:40",
        "internal/http/admin_routes.go:18"
      ]
    },
    {
      "id": "C2",
      "name": "Settlement",
      "description": "Closing out shipped orders.",
      "journey_ids": [
        "J4"
      ],
      "rationale": "The only journey run by automation rather than a person.",
      "evidence": [
        "deploy/cronjob-settle.yaml:7"
      ]
    }
  ],
  "sources_read": [
    "README.md",
    "docs/api.md",
    "internal/http/routes.go"
  ],
  "surface_coverage": "3 of 5 public HTTP routes"
}
```
