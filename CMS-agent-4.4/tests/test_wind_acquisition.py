import numpy as np
import pytest
from app.services.extension_inputs import scada_values


def test_w07():
    assert scada_values({"equipment_id":"WT-03","rpm":12})["equipment_id"]=="WT-03"


def test_w01():
    from extensions.wind_2ts_main_bearing.src.acquisition import angle
    for i,ppr in [(1,1),(100,1),(100,2),(12.5,2)]:
        ref=dict(axis_id="main" if i==1 else "generator",kind="pulses",ratio=i,ppr=ppr,source="fixture",
                 clock="DAQ",direction=1,missing=False,quality="verified")
        ticks=np.linspace(0,120000,int(6*i*ppr)+1)
        a,m=angle(120001,4000,ref,ticks)
        assert abs(m["revolutions"]-6)<1e-6 and abs(m["rpm"]-12)<1e-6
        with pytest.raises(ValueError): angle(120001,4000,ref,np.delete(ticks,3))
        with pytest.raises(ValueError): angle(120001,4000,{**ref,"ratio":None},ticks)


@pytest.mark.parametrize("hz,target",[(51.4,1),(51.8,3),(.2,1),(.6,3)])
def test_w02(hz,target):
    from extensions.wind_2ts_main_bearing.src.acquisition import tracked
    t=np.arange(120000)/4000
    f,y,info=tracked(np.sin(2*np.pi*hz*t),4000,t*.2,6)
    amplitude=y[np.argmin(abs(f-target))]
    assert amplitude<=.01 if hz>50 else abs(amplitude-1)<.05

