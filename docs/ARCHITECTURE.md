# V1 architecture

## Transaction flow

1. The USB camera continuously supplies frames to the Raspberry Pi.
2. LiteRT performs local inference. The presence engine filters repeated observations and identifies a newly present class.
3. The Pi sends an idempotent event containing a unique `client_event_id` to the backend.
4. The backend validates the active session, product catalog and cart state, then commits the transaction.
5. The backend response replaces the Pi's local cart view, keeping the frontend and edge device aligned.
6. A GM65 barcode scan requests immediate removal. A barcode not present in the cart is rejected without changing quantity.

```mermaid
sequenceDiagram
    participant C as USB camera
    participant P as Raspberry Pi
    participant G as GM65
    participant A as FastAPI
    participant D as Database
    participant W as Web frontend

    C->>P: frame
    P->>P: LiteRT inference + presence logic
    P->>A: POST add decision (client_event_id)
    A->>D: validate and commit
    D-->>A: authoritative cart
    A-->>P: accepted/rejected + cart
    A-->>W: current session/cart
    G->>P: barcode
    P->>A: POST remove decision
    A->>D: remove only if barcode is in cart
    D-->>A: authoritative cart
    A-->>P: result + cart
```

## Design choices

- **Edge inference:** keeps camera images local and reduces cloud round-trip latency.
- **Backend authority:** prevents the UI and Pi from maintaining conflicting cart totals.
- **Idempotent client event IDs:** allow pending events to be retried without duplicate transactions.
- **Stable Linux device paths:** `/dev/serial/by-id` and `/dev/v4l/by-id` avoid device-number changes after reboot.
- **PostgreSQL production / SQLite development:** provides a simple local mode without changing domain logic.

