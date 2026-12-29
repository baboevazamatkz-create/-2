"""Strict JSON at boundaries where an untrusted language model proposes data."""
import json
import math


def loads(raw):
    """Reject ambiguous JSON and non-finite numbers instead of last-key wins."""
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("duplicate JSON key")
            result[key] = value
        return result

    def invalid_constant(_):
        raise ValueError("non-finite JSON")

    def finite_float(text):
        value = float(text)
        if not math.isfinite(value):
            raise ValueError("non-finite JSON")
        return value

    return json.loads(raw, object_pairs_hook=unique, parse_constant=invalid_constant,
                      parse_float=finite_float)
