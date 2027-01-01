CC ?= gcc
CXX ?= g++
GCOV ?= gcov
BUILD_DIR ?= build

.PHONY: test test-cpp clean

test:
	mkdir -p "$(BUILD_DIR)"
	$(CC) --coverage -O0 -Wall -Wextra -c calc.c -o "$(BUILD_DIR)/calc.o"
	$(CC) --coverage -O0 -Wall -Wextra -c test_calc.c -o "$(BUILD_DIR)/test_calc.o"
	$(CC) --coverage "$(BUILD_DIR)/calc.o" "$(BUILD_DIR)/test_calc.o" -o "$(BUILD_DIR)/test_calc"
	"$(BUILD_DIR)/test_calc"
	(cd "$(BUILD_DIR)" && $(GCOV) calc.o)

test-cpp:
	mkdir -p "$(BUILD_DIR)"
	$(CXX) --coverage -O0 -Wall -Wextra -c cpp_bonus.cpp -o "$(BUILD_DIR)/cpp_bonus.o"
	$(CXX) --coverage -O0 -Wall -Wextra -c test_cpp_bonus.cpp -o "$(BUILD_DIR)/test_cpp_bonus.o"
	$(CXX) --coverage "$(BUILD_DIR)/cpp_bonus.o" "$(BUILD_DIR)/test_cpp_bonus.o" -o "$(BUILD_DIR)/test_cpp_bonus"
	"$(BUILD_DIR)/test_cpp_bonus"
	(cd "$(BUILD_DIR)" && $(GCOV) cpp_bonus.o)

clean:
	rm -rf "$(BUILD_DIR)"
