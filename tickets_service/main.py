import sys
import uuid


from fastapi import FastAPI
from pydantic import BaseModel

app = FastAPI(title="Tickets Service")


class TicketRequest(BaseModel):
    event_id: int
    event_title: str
    name: str
    email: str


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/tickets", status_code=201)
def issue_ticket(req: TicketRequest):
    code = f"TKT-{req.event_id}-{uuid.uuid4().hex[:8].upper()}"
    sys.stdout.write(
        f"Issued ticket {code} for event={req.event_id} email={req.email}\n"
    )
    sys.stdout.flush()
    return {"ticket_code": code, "event_id": req.event_id, "email": req.email}
