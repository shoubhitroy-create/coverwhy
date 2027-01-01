CC ?= gcc
GCOV ?= gcov
BUILD_DIR ?= build

.PHONY: test clean

test:
	mkdir -p "$(BUILD_DIR)"
	$(CC) --coverage -O0 -Wall -Wextra -c calc.c -o "$(BUILD_DIR)/calc.o"
	$(CC) --coverage -O0 -Wall -Wextra -c test_calc.c -o "$(BUILD_DIR)/test_calc.o"
	$(CC) --coverage "$(BUILD_DIR)/calc.o" "$(BUILD_DIR)/test_calc.o" -o "$(BUILD_DIR)/test_calc"
	"$(BUILD_DIR)/test_calc"
	(cd "$(BUILD_DIR)" && $(GCOV) calc.o)

clean:
	rm -rf "$(BUILD_DIR)"
