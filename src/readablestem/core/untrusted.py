"""Validation of data that a confined child sent.

`validator` gives the model's own validator, except that every list and dict ends at its first wrong
item, where pydantic keeps an error for each. Right data gives the same objects, and wrong data the
same exception type with fewer errors in it.
"""

from __future__ import annotations

from functools import cache
from typing import Any

from pydantic import BaseModel, TypeAdapter
from pydantic_core import SchemaValidator

_MANY = frozenset({"list", "dict", "tuple", "set", "frozenset"})


@cache
def validator(model: type[BaseModel]) -> SchemaValidator:
    schema = _to_first_error(TypeAdapter(model).core_schema)
    # (else pydantic takes the validator each model already has, which goes on to the last item)
    return SchemaValidator(schema, _use_prebuilt=False)


def _to_first_error(schema: Any) -> Any:
    if isinstance(schema, dict):
        inner = {key: _to_first_error(value) for key, value in schema.items()}
        return inner | {"fail_fast": True} if inner.get("type") in _MANY else inner
    if isinstance(schema, list | tuple):
        return type(schema)(map(_to_first_error, schema))
    return schema
