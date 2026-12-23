# Checking an H3 parallel pair

Only pair two inverters that share one physical grid meter. Two inverters in the same Home Assistant entry can also serve independent installations. Leave those unpaired.

## Setup

1. Under Configure, select either inverter and open Parallel system (preview).
2. Choose the inverter wired to the meter as master. Enter each battery's nominal capacity in kWh against the displayed inverter. Use 0 for an inverter without a battery.
3. Check the FoxESS Parallel System device. To disable the preview, set the master to None. Check the assignment again when replacing an inverter.

Pairing does not configure the inverters or edit the Energy Dashboard. The preview uses existing readings. Keep the contributing entities enabled. You can disable unused PV string power entities and reload the integration. A zero reading by itself does not identify an unused string.

## What to compare

| Measurement                       | Expected result                                                                    |
| --------------------------------- | ---------------------------------------------------------------------------------- |
| Solar power                       | Sum of the enabled string powers from both inverters. Count each string once.      |
| Inverter AC power                 | Signed sum of R, S and T on both inverters. Negative values are possible.          |
| Solar energy and yield            | Separate daily and lifetime sums. Never add yield to solar energy.                 |
| Battery power and energy counters | Sum each direction separately across inverters with batteries.                     |
| Battery SoC                       | Sum of each capacity multiplied by its SoC, divided by total capacity.             |
| Estimated stored energy           | Sum of each capacity multiplied by its fractional SoC, before reserves and losses. |
| Grid and household load           | Keep the existing meter or master reading. There is no second meter to add.        |

With 8.64 kWh at 8% on one inverter and no battery on the other, expect 8% and 0.6912 kWh. With no batteries the six PV, AC and yield readings remain. SoC and stored energy require an inverter-level SoC on every battery host. Separate bank readings alone are insufficient.

## Checks before using totals

- Compare both inverters in stable daylight. The polls are independent. Compare PV against PV and AC against AC. A correct sum cannot fix a wrong source register.
- In one parallel H3 Classic capture on Manager 1.97, the string registers showed 151 W and 108 W. The older PV1 registers gave 69 W and 0 W. Those inputs produce different sums, 259 W and 69 W. Check the string readings first.
- Check that a missing reading, disconnect or three poll intervals without a complete sample make the affected total unavailable. An inverter with no battery should have no effect on battery availability.
- At midnight compare daily values only after both inverters have reported on the new local date. Device reset times can differ.
- Lifetime readings include energy recorded before pairing. Compare changes over the same period. Changing membership can jump the combined reading.

These preview sensors have no statistics state class. Adding both individual sources and a combined source to an energy balance would double count production.
