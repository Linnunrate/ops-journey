from pydantic import BaseModel


class TagOut(BaseModel):
    name: str
    host_count: int
