"""Pure-Python core of the storage planner (no Home Assistant imports).

Everything in this package can be tested without Home Assistant:

* ``planner``  - optimal charge/hold planning via dynamic programming
* ``profile``  - load profile (median per weekday and hour)
* ``forecast`` - bring prices/PV onto an hourly grid, spread daily PV values
"""
