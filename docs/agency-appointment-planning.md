# Agency appointment planning

This is an internal scheduling aid for agency delivery work, not a booking provider.

## Capabilities
- Create client- and optional project-linked appointment plans.
- Store timezone-aware start and end instants normalized to UTC.
- Reject missing timezone offsets, invalid intervals, durations over 24 hours, and overlapping non-cancelled appointments.
- Filter the appointment list by client and time window.
- Track planned, completed and cancelled states. Cancelled appointments no longer block a time slot.

## API
- GET/POST /api/agency/appointments
- PATCH /api/agency/appointments/{id}

All endpoints use dashboard authentication and local SQLite storage. No calendar provider is connected; no invitations, reminders, video links, external bookings or client messages are created.

## Scheduling correctness
- UTC timestamps retain second precision after normalization.
- Overlap checks run inside an immediate SQLite write transaction so simultaneous local requests are serialized.
- Changing a cancelled or completed item back to planned rechecks for conflicts before updating its status.
