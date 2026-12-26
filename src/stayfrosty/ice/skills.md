# ice skills: FanControl configuration files

Read this before writing or changing any code that touches FanControl JSON. ice is deterministic code and this file is its reference for the format. frosty never sees the raw JSON (design section 8).

Status: draft, reviewed on 2026-12-26. It is based on one minimal synthetic example (config version 291), on the owner's fuller sanitised config (placeholders for identifiers, not committed) and on the FanControl documentation.

## 1. Sources and evidence tags

FanControl is a Windows fan control app by Rem0o. Its documentation is at https://getfancontrol.com/docs/. Its sources are closed, and its release repository (https://github.com/Rem0o/FanControl.Releases) publishes binaries, not a JSON schema. The config format is therefore not officially specified, which is why every statement below carries a tag.

The app can start with a given config using `FanControl.exe -c yourConfig.json`, so applying a change means the user loads the validated file. ice never writes to the live config.

Tags:

- **File**: seen in the example file, or in the owner's fuller config.
- **Docs**: stated in the FanControl documentation or release page.
- **Community**: stated in a public discussion or issue, not by the documentation. Treat as likely, not certain.
- **Reported**: the owner's claim, from another LLM's analysis of a log. Not verified by this project.
- **Assumed**: a working assumption. A test or an app check must confirm it before ice relies on it.

## 2. The example

`examples/fancontrol_config.example.json` is a bare-bones, synthetic config: one fan, one CPU, one GPU and one NVMe drive, and no motherboard sensor. Names in angle brackets, such as `<GPU>`, are placeholders. A real file holds real hardware identifiers, so real configs and their history live in a private repository, never in this one.

The example is simplified. It does not represent a full system, so do not infer limits or logic from it alone. Code written only against it will miss the cases below.

### What a full system adds

All of these appear in the owner's fuller sanitised config (**File**, not committed):

- Many controls: case fans, a CPU fan and each GPU's fans, each pointing to a curve.
- One Graph curve and one Time Average sensor per heat source, with a different averaging window for each source.
- Mix sensors over several inputs: a Max over several motherboard temperatures, over a GPU's hot spot and memory junction, and over several NVMe drives.
- A motherboard Graph curve and Time Average sensor.
- A Mix curve over more curves than the example has, feeding the case fans, while CPU and GPU fans use their own Graph curve directly instead of the Mix.
- Flat curves (a fixed percent) on unused headers, which can be hidden.
- Duplicate fan sensor entries, and calibration tables with different shapes per fan.

Tests must cover each of these (section 11).

## 3. How a fan speed is made

```
hardware sensors
  -> Mix sensor (Max of several sensors)      optional
  -> Time Average sensor (last N seconds)     smooths spikes
  -> Graph curve (temperature -> percent, with hysteresis)
  -> Mix curve (Max of several curves)
  -> Control (offset, limits, start and stop, step limits) -> fan
```

In the example, the CPU, GPU and NVMe each have a Graph curve fed by a Time Average sensor (10, 20 and 20 seconds). The `Case Mix` curve takes the highest of the three, and the fan follows it. **File**

### Sensor identifiers and plugins

Identifiers that start with `HWInfo/` most likely come from the FanControl.HWInfo plugin, which imports HWiNFO sensor data. NVIDIA GPU hot spot and memory junction temperatures can also come from the FanControl.NvThermalSensors plugin. The plugins exist per the release page (**Docs**). The link to these identifiers is **Assumed**.

Consequence: the sensor names in the local `config/sensors.yaml` should match the sensors the curves use, so that a candidate curve can be backtested against the logged temperatures of the same sensors.

## 4. Object reference

| Path | Meaning | Tag |
|---|---|---|
| `__VERSION__` | Config version, a string (`"291"`) | File |
| `FanControl.Controls[]` | One per fan header: `NickName`, `Identifier`, `SelectedFanCurve.Name`, `SelectedOffset`, `SelectedStart`, `SelectedStop`, `MinimumPercent`, `MaximumPercent`, `SelectedCommandStepUp`, `SelectedCommandStepDown`, `Calibration` | File |
| Other control keys | `IsHidden`, `Enable`, `PairedFanSensor` (with `Identifier` and `Mode`), `ManualControl`, `ManualControlValue`, `ForceApply`. Opaque to ice: copy unchanged | File |
| `SelectedOffset`, `SelectedStart`, `SelectedStop` | Percent. Offset is added to the curve value. Start is the value used to kick a fan out of a stop. Stop is the value below which the control snaps to 0 percent | Docs |
| `SelectedCommandStepUp`, `SelectedCommandStepDown` | Maximum rate of change going up and down, in percent. The time unit is not documented. A user issue says per second | Docs, Community |
| `Calibration` | List of `[percent, rpm, flag]`. Gives the RPM measured at each duty step. The flag is `false` on every row in the owner's config and its meaning is unknown. It may mark calibration avoid points | File, Assumed |
| `FanControl.CustomSensors[]` | Time Average: `SelectedTempSource`, `SelectedTime` (seconds). Mix: `SelectedSensors`, `SelectedMixFunction` | File, Docs |
| `FanControl.FanCurves[]` | Graph: `Points`, `SelectedTempSource`, `HysteresisConfig`. Mix: `SelectedFanCurves`, `SelectedMixFunction`. Flat: `Percent` | File, Docs |
| Graph curve limits | `MinimumTemperature` (20), `MaximumTemperature` (120), `MaximumCommand` (100) and `CommandMode`. Read-only for ice | File |
| `Points` | Strings of the form `temperature,percent`, for example `45,25` | File |
| `HysteresisConfig` | `ResponseTimeUp`, `ResponseTimeDown`, `HysteresisValueUp`, `HysteresisValueDown`, `IgnoreHysteresisAtLimits` | File |
| `FanControl.FanSensors[]` | Fan RPM sensors | File |
| `Sensors`, `MainWindow` | App settings. Opaque to ice | File |

### Hysteresis and response time

The documentation describes hysteresis as the minimum temperature difference needed for a change, and response time as the minimum time for a change (**Docs**). A community explanation adds that hysteresis is stateful. It remembers the temperature at the last change, and a new change fires after the temperature has stayed at least the hysteresis value away from that point for the full response time, in consecutive seconds (**Community**).

The values in the owner's config (hysteresis 3 to 8, response time 2 to 10) fit degrees C and seconds (**File**). Up and Down have separate values.

Some third-party pages describe response time as smoothing of the speed command. That conflicts with the documentation and is not used here. The backtest models a dwell trigger until a log shows otherwise.

## 5. Mix function numbers

The two enums are different. Copy both numbers unchanged.

| Where | Value | Meaning | Tag |
|---|---|---|---|
| Fan curve Mix (`FanCurves[].SelectedMixFunction`) | 0 | Max: the highest duty of the sub-curves | Reported |
| Sensor Mix (`CustomSensors[].SelectedMixFunction`) | 1 | Max: the highest of the sensors | File |
| Any other value | unknown | Docs list Max, Min, Average, Sum and Subtract for curve and sensor mixes, but not their numbers | Docs |

Evidence for the first row, as reported by the owner: in the log `logging-20261226-4.CSV` at idle, the five curves sat near 23, 29, 35, 29 and 33 percent, and the fan locked near 35 percent. That fits Max, not an average of about 30. The one curve mix in the owner's config uses 0, but a nickname is user text and does not prove the function.

The second row has File support: every sensor mix in the owner's config is nicknamed Max and uses 1. Nicknames are user text, so this supports the claim and does not prove it.

ice must treat any other value as opaque and refuse to edit a curve that uses it.

## 6. Simplified pseudocode

Hysteresis and response times are left out for clarity.

```python
def fan_duty(control, temps, history):
    curve = curves[control["SelectedFanCurve"]["Name"]]
    duty = evaluate(curve, temps, history) + control["SelectedOffset"]
    duty = clamp(duty, control["MinimumPercent"], control["MaximumPercent"])
    duty = start_stop(duty, control["SelectedStart"], control["SelectedStop"])  # docs
    return step_limit(
        duty, control["SelectedCommandStepUp"], control["SelectedCommandStepDown"]
    )  # docs; time unit unconfirmed


def evaluate(curve, temps, history):
    if "Points" in curve:  # Graph curve
        t = read_sensor(curve["SelectedTempSource"]["Identifier"], temps, history)
        return interpolate(curve["Points"], t)  # linear between points (assumed)
    if "SelectedFanCurves" in curve:  # Mix curve
        values = [evaluate(curves[c["Name"]], temps, history) for c in curve["SelectedFanCurves"]]
        return CURVE_MIX[curve["SelectedMixFunction"]](values)  # 0 -> max (reported)
    return curve["Percent"]  # Flat curve


def read_sensor(identifier, temps, history):
    sensor = custom_sensors.get(identifier)
    if sensor is None:
        return temps[identifier]  # raw hardware sensor
    if identifier.startswith("Time/"):  # Time Average sensor
        source = sensor["SelectedTempSource"]["Identifier"]
        return mean(history[source], last_seconds=sensor["SelectedTime"])
    values = [
        read_sensor(s["Identifier"], temps, history) for s in sensor["SelectedSensors"]
    ]  # Mix sensor
    return SENSOR_MIX[sensor["SelectedMixFunction"]](values)  # 1 -> max (reported)
```

## 7. Worked example

The averaged inputs are CPU 55, GPU 62 and NVMe 58 degrees C. Interpolation is linear between points. **Assumed**

| Curve | Points used | Duty |
|---|---|---|
| CPU Graph | 45,25 and 60,45 | 38.3 % |
| GPU Graph | 60,45 and 70,60 | 48.0 % |
| NVMe Graph | 55,0 and 60,15 | 9.0 % |
| Case Mix (Max) | highest of the three | 48.0 % |

The fan starts at 35 percent, so it runs. Linear interpolation of the fan's `Calibration` between 40 percent (1440 rpm) and 50 percent (1743 rpm) gives about 1682 rpm. **Assumed**

## 8. What ice may change

| Allowed in v0.1 | Condition |
|---|---|
| `Points` of Graph curves | Passes every rule in section 9 |
| `HysteresisConfig` values | Within `policy/bounds.yaml` |
| `SelectedTime` of Time Average sensors | Within `policy/bounds.yaml` |

Everything else is read-only: identifiers, nicknames, curve and sensor references, mix function numbers, `Calibration`, start and stop, min and max percent, step limits, curve limits (`MinimumTemperature`, `MaximumTemperature`, `MaximumCommand`, `CommandMode`), `Sensors` and `MainWindow`. Unknown keys must be copied through unchanged. ice must not add or remove controls, curves or sensors.

## 9. Validation rules for a proposed file

1. The file parses as JSON and `__VERSION__` is one the adapter knows.
2. Every reference resolves: curve names, sensor identifiers and `SelectedFanCurves` entries exist.
3. Each `Points` entry is `temperature,percent` with numbers, temperatures strictly increase, and every temperature lies within the curve's `MinimumTemperature` and `MaximumTemperature`.
4. Duty never decreases as temperature rises.
5. The top point reaches 100 percent at a temperature below the throttle point in `policy/slate_protect.md`.
6. No duty below the floor in `policy/bounds.yaml`, and no step between points larger than the maximum step.
7. Mix function numbers are unchanged, and only 0 for curves and 1 for sensors are accepted for editing.
8. The diff touches only the fields in section 8. Compare parsed data, not text, because key order and spacing may change.

## 10. Quirks seen in the owner's real configuration

- The same fan sensor can be listed twice in `FanSensors`. Keep duplicates.
- A control can be enabled but hidden on a flat 0 percent curve. ice should warn, not change it.
- `MinimumPercent` is 0 on every control, so the app does not enforce a floor. The floor comes from ice.
- Calibration shows 0 rpm at the lowest steps. Below the start and stop values the fan does not spin.
- `SelectedStart` is above `SelectedStop` on every enabled control, by 3 to 5 percentage points.
- The nickname of a curve or sensor is user text. Do not infer a mix function from it.
- The third value in every calibration row is `false`.

## 11. Review status

### Confirmed or supported (reviewed 2026-12-26)

- Units of offset, start and stop are percent (Docs, and the config values fit the calibration steps).
- Hysteresis is in degrees and response time is in seconds, with the dwell behaviour in section 4 (Docs, Community, File).
- Sensor mix number 1 is Max (File, from the owner's config).
- The adapter target, version 291, is the current release listed on a download page dated 2026-12-25. The version gate remains the standing rule for newer versions.

### Still to confirm before M5

Each test uses a copy of the config in the FanControl UI, loaded with `-c`. Never edit the live config.

- Graph curve output outside the first and last points, and its link to `MinimumTemperature` and `MaximumTemperature`. The docs state the behaviour only for the Linear curve. Test: compare a log of fan duty with the curve below the first point.
- Interpolation between points is linear. Same test.
- Curve mix numbers: Max is 0 (Reported). Change a test curve mix to Min, Average, Sum and Subtract and compare the saved `SelectedMixFunction` values.
- Sensor mix numbers other than Max. Same test on a test sensor mix, if ice ever needs them.
- Calibration avoid points: release notes describe a setting that stops a fan from running at chosen percentages (**Docs**). Tick one on a test step and check whether the third calibration value becomes `true`. Once understood, ice must never propose a duty that lands on an avoid point. Until then, copy the field unchanged.
- The time unit of the step limits (percent per what).
- Adapter tests must use a larger generated fixture that covers everything in section 2, "What a full system adds". The minimal example is not enough. The owner's fuller config can be the template for the generator, but it is not committed.
