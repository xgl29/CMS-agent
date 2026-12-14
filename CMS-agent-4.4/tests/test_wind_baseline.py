from extensions.wind_2ts_main_bearing.src.baseline import assess
import pytest


@pytest.mark.parametrize("change",[{"equipment_id":"WT-02"},{"healthy_at":"2027-01-01T00:00:00Z"},
  {"health":"unknown"},{"alarm":True},{"band_hz":[1,2]},{"rpm":21},{"active_power_mw":None},{"value":None}])
def test_isolation(change):
    key=dict(equipment_id="WT-03",band_hz=[500,1200])
    now=dict(rpm=12,active_power_mw=3.6,timestamp="2026-02-01T00:00:00Z",value=10)
    rows=[dict(**key,rpm=12,active_power_mw=3.6,timestamp=f"2026-01-0{i}T00:00:00Z",event_id=str(i),
               healthy_at="2026-01-20T00:00:00Z",health="healthy",value=i) for i in range(1,6)]
    assert assess(key,now,rows)["usable"]
    assert assess(key,now,[dict(x,value=1) for x in rows])["z"] is None
    assert assess(key,now,rows[:1]*5)["count"]==1
    assert not assess(key,now,[dict(x,**change) for x in rows])["usable"]

