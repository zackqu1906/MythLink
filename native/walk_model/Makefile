BUILD ?= build
CROSS_COMPILE ?= arm-none-eabi-
CPU_FLAGS ?= -mcpu=cortex-m33 -mthumb -mfpu=fpv5-sp-d16 -mfloat-abi=hard -mfp16-format=ieee
CFLAGS_COMMON = -std=c99 -Os -Wall -Wextra -Werror -ffp-contract=off -fno-math-errno

.PHONY: size selftest
size: $(BUILD)/walk_size.elf
	$(CROSS_COMPILE)size -A $(BUILD)/walk_model.o $<
	$(CROSS_COMPILE)nm -u $(BUILD)/walk_model.o
	cat $(BUILD)/walk_model.su

$(BUILD):
	mkdir -p "$@"

$(BUILD)/walk_model.o: walk_model.c walk_model.h walk_weights.inc | $(BUILD)
	$(CROSS_COMPILE)gcc $(CPU_FLAGS) $(CFLAGS_COMMON) -fstack-usage -ffunction-sections -fdata-sections -c $< -o "$@"

# The entry point keeps every inference dependency. This ELF measures linked
# code and constants; a caller supplies the input and workspace in firmware.
$(BUILD)/walk_size.elf: $(BUILD)/walk_model.o
	$(CROSS_COMPILE)gcc $(CPU_FLAGS) -nostartfiles --specs=nano.specs --specs=nosys.specs \
	    -Wl,--gc-sections,-e,walk_score,-Map,$(BUILD)/walk_size.map $< -lm -o "$@"

selftest: $(BUILD)/selftest
	"$<"

$(BUILD)/selftest: walk_model.c walk_model.h walk_weights.inc selftest.c | $(BUILD)
	$(CC) $(CFLAGS_COMMON) walk_model.c selftest.c -lm -o "$@"
