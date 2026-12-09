"""Pure-Python core of the storage planner (no Home Assistant imports).

Everything in this package can be tested without Home Assistant:

* ``planner``  - finds the cheapest plan (start reading here for the idea)
* ``battery``  - what happens in one hour, and what it costs
* ``explanation`` - turns a plan into text
* ``models``   - battery settings, hours, plan
* ``profile``  - load profile (median per weekday and hour)
* ``forecast`` - bring prices/PV onto an hourly grid, spread daily PV values
"""
