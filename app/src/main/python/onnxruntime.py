from types import SimpleNamespace as NS
import numpy as np
from java import jclass

TYPES = {"float32": "FLOAT", "int64": "INT64", "int32": "INT32", "uint8": "UINT8", "bool": "BOOL"}
NUMPY = {v: k for k, v in TYPES.items()}


class SessionOptions:
    pass


class InferenceSession:
    def __init__(self, path, *args, **kwargs):
        self.s = jclass("app.ketab.Ort")(str(path))

    def get_inputs(self):
        return [NS(name=str(n)) for n in self.s.inputNames()]

    def get_modelmeta(self):
        return NS(custom_metadata_map={str(k): str(self.s.metaValue(k)) for k in self.s.metaKeys()})

    def run(self, _, feed):
        a = [np.ascontiguousarray(v) for v in feed.values()]
        out = self.s.run(list(feed), [x.tobytes() for x in a], [list(x.shape) for x in a],
                         [TYPES[x.dtype.name] for x in a])
        return [np.frombuffer(bytes(o.data), NUMPY[str(o.type)]).reshape(tuple(o.shape)) for o in out]
