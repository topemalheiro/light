"""Light: a two-way translator between C and Pd patches (the mirror image of Heavy).

C -> Pd turns C code into a plugdata patch made of c.* abstractions; Pd -> C reads such a
patch back into readable C. See README.md.
"""

__version__ = '0.0.1'
