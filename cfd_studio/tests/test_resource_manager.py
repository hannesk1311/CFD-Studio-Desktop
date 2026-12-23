import pytest

from cfd_studio.core.resource_manager import (
    Hardware, Profile, estimate_memory_gb, memory_warning, parse_lscpu, parse_meminfo,
    suggest_processes,
)
from cfd_studio.solver.case_generator import decompose_par_dict

LSCPU_RYZEN = """\
Architecture:            x86_64
CPU(s):                  16
Model name:              AMD Ryzen 7 7700X 8-Core Processor
Thread(s) per core:      2
Core(s) per socket:      8
Socket(s):               1
"""

MEMINFO = """\
MemTotal:       49283072 kB
MemFree:         1000000 kB
MemAvailable:   41943040 kB
"""


def test_parse_lscpu_counts_physical_cores():
    model, cores, logical = parse_lscpu(LSCPU_RYZEN)
    assert "Ryzen" in model
    assert (cores, logical) == (8, 16)


def test_parse_meminfo():
    total, avail = parse_meminfo(MEMINFO)
    assert total == pytest.approx(47.0, abs=0.1)
    assert avail == pytest.approx(40.0, abs=0.1)


RYZEN = Hardware("Ryzen", physical_cores=8, logical_processors=16,
                 memory_total_gb=47, memory_available_gb=40)


@pytest.mark.parametrize("profile, expected", [
    (Profile.BACKGROUND, 2), (Profile.BALANCED, 6), (Profile.MAXIMUM, 8),
])
def test_profiles_use_physical_cores(profile, expected):
    assert suggest_processes(RYZEN, profile, 5_000_000) == expected


def test_small_mesh_limits_process_count():
    assert suggest_processes(RYZEN, Profile.MAXIMUM, 25_000) == 2
    assert suggest_processes(RYZEN, Profile.MAXIMUM, 5_000) == 1


def test_memory_estimate_and_warning():
    assert estimate_memory_gb(1_000_000, 1) == pytest.approx(1.65)
    assert memory_warning(RYZEN, 3_000_000, 8) is None
    assert "wslconfig" in memory_warning(RYZEN, 30_000_000, 8)


def test_decomposition_dict():
    text = decompose_par_dict(4)
    assert "numberOfSubdomains 4;" in text and "(1 1 4)" in text
    assert "method          scotch;" in decompose_par_dict(4, "scotch")
    with pytest.raises(ValueError):
        decompose_par_dict(1)
