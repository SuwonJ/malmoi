PYTHON3 ?= python3
CC ?= cc
AR ?= ar
CPPFLAGS ?= -Iinclude
CFLAGS ?= -std=c11 -O2 -Wall -Wextra -Wpedantic -Werror
LDLIBS ?= -lm
BUILD_DIR ?= build/core
EXEEXT ?=
EXAMPLE_LDFLAGS ?=
ifeq ($(OS),Windows_NT)
EXEEXT = .exe
EXAMPLE_LDFLAGS = -municode
endif
SOURCES = src/vecdb.c src/malmoi.c src/internal/search_backend.c src/internal/lexical.c
OBJECTS = $(BUILD_DIR)/vecdb.o $(BUILD_DIR)/malmoi.o $(BUILD_DIR)/search_backend.o $(BUILD_DIR)/lexical.o $(BUILD_DIR)/bridge.o $(BUILD_DIR)/refine.o

ifeq ($(PYTHON_SEARCH),1)
CPPFLAGS += -DMALMOI_WITH_PYTHON_SEARCH
CFLAGS += -pthread
LDLIBS += -pthread
OBJECTS += $(BUILD_DIR)/python_search.o
endif
ifeq ($(NATIVE_INDEX),1)
CPPFLAGS += -DMALMOI_WITH_NATIVE_INDEX -I$(KIWI_ROOT)/include
CFLAGS += -pthread
LDLIBS += -L$(KIWI_ROOT)/lib -Wl,-rpath,$(KIWI_ROOT)/lib -lkiwi -pthread
OBJECTS += $(BUILD_DIR)/native_lexical.o $(BUILD_DIR)/sha256.o
endif
HEADERS = include/vecdb.h include/malmoi.h src/internal/search_backend.h src/internal/lexical.h
.PHONY: all core search-cli test core-test search-test fixture sanitize check demo-b demo-c demo-d
all: search-cli
$(BUILD_DIR):
ifeq ($(OS),Windows_NT)
	if not exist "$(BUILD_DIR)" mkdir "$(BUILD_DIR)"
else
	mkdir -p "$(BUILD_DIR)"
endif
$(BUILD_DIR)/vecdb.o: src/vecdb.c $(HEADERS) | $(BUILD_DIR)
	$(CC) $(CPPFLAGS) $(CFLAGS) -c $< -o $@
$(BUILD_DIR)/malmoi.o: src/malmoi.c $(HEADERS) | $(BUILD_DIR)
	$(CC) $(CPPFLAGS) $(CFLAGS) -c $< -o $@
$(BUILD_DIR)/search_backend.o: src/internal/search_backend.c $(HEADERS) | $(BUILD_DIR)
	$(CC) $(CPPFLAGS) $(CFLAGS) -c $< -o $@
$(BUILD_DIR)/lexical.o: src/internal/lexical.c $(HEADERS) | $(BUILD_DIR)
	$(CC) $(CPPFLAGS) $(CFLAGS) -c $< -o $@
$(BUILD_DIR)/libmalmoi.a: $(OBJECTS)
	$(RM) $@
	$(AR) rcs $@ $^
$(BUILD_DIR)/malmoi_cli$(EXEEXT): examples/malmoi_cli.c examples/cli_args.h $(BUILD_DIR)/libmalmoi.a
	$(CC) $(CPPFLAGS) $(CFLAGS) $< $(BUILD_DIR)/libmalmoi.a $(LDFLAGS) $(EXAMPLE_LDFLAGS) $(LDLIBS) -o $@
$(BUILD_DIR)/%$(EXEEXT): examples/%.c src/vecdb.c $(HEADERS) | $(BUILD_DIR)
	$(CC) $(CPPFLAGS) $(CFLAGS) src/vecdb.c $< $(LDFLAGS) $(EXAMPLE_LDFLAGS) $(LDLIBS) -o $@
$(BUILD_DIR)/test_vecdb$(EXEEXT): tests/test_vecdb.c src/vecdb.c $(HEADERS) | $(BUILD_DIR)
	$(CC) $(CPPFLAGS) $(CFLAGS) src/vecdb.c $< $(LDFLAGS) $(LDLIBS) -o $@
$(BUILD_DIR)/test_search$(EXEEXT): tests/test_search.c src/vecdb.c src/internal/search_backend.c src/internal/lexical.c $(HEADERS) | $(BUILD_DIR)
	$(CC) $(CPPFLAGS) $(CFLAGS) src/vecdb.c src/internal/search_backend.c src/internal/lexical.c $< $(LDFLAGS) $(LDLIBS) -o $@
search-cli: $(BUILD_DIR)/malmoi_cli$(EXEEXT)
core: search-cli $(BUILD_DIR)/inspect$(EXEEXT) $(BUILD_DIR)/test_vecdb$(EXEEXT)
fixture:
	$(PYTHON3) tools/make_fixture.py --count 1000 --output build/fixtures/dev-1000.mlm --export-input
search-test: search-cli $(BUILD_DIR)/test_search$(EXEEXT)
	$(BUILD_DIR)/test_search$(EXEEXT) tests/fixtures/small.mlm
	$(PYTHON3) -S tests/test_public_api.py --cli $(BUILD_DIR)/malmoi_cli$(EXEEXT)
$(BUILD_DIR)/test_word_enumeration$(EXEEXT): tests/test_word_enumeration.c $(BUILD_DIR)/libmalmoi.a
	$(CC) $(CPPFLAGS) $(CFLAGS) $< $(BUILD_DIR)/libmalmoi.a $(LDFLAGS) $(LDLIBS) -o $@
core-test: core fixture search-test $(BUILD_DIR)/test_word_enumeration$(EXEEXT)
	MALMOI_DATA=tests/fixtures/small.mlm $(BUILD_DIR)/test_word_enumeration$(EXEEXT)
	$(BUILD_DIR)/test_vecdb$(EXEEXT) build/fixtures/dev-1000.mlm
	$(PYTHON3) -S tests/test_compatibility.py --inspect $(BUILD_DIR)/inspect$(EXEEXT)
test check: core-test
sanitize:
	$(MAKE) core-test BUILD_DIR=build/sanitize CFLAGS="-std=c11 -O1 -g -Wall -Wextra -Wpedantic -Werror -fsanitize=address,undefined -fno-omit-frame-pointer" LDFLAGS="-fsanitize=address,undefined"
demo-b: $(BUILD_DIR)/word_demo$(EXEEXT) fixture
	$(BUILD_DIR)/word_demo$(EXEEXT) build/fixtures/dev-1000.mlm
demo-c: $(BUILD_DIR)/sense_demo$(EXEEXT) fixture
	$(BUILD_DIR)/sense_demo$(EXEEXT) build/fixtures/dev-1000.mlm
demo-d: $(BUILD_DIR)/game_demo$(EXEEXT) fixture
	$(BUILD_DIR)/game_demo$(EXEEXT) build/fixtures/dev-1000.mlm

.PHONY: python-tools-test
python-tools-test:
	$(PYTHON3) -m unittest discover -s tests -p 'test_python_tools.py' -v
	$(PYTHON3) -m unittest discover -s tests -p 'test_export_e5.py' -v


$(BUILD_DIR)/bridge.o: src/bridge.c include/malmoi_bridge.h $(HEADERS) | $(BUILD_DIR)
	$(CC) $(CPPFLAGS) $(CFLAGS) -c $< -o $@
$(BUILD_DIR)/bridge_cli$(EXEEXT): examples/bridge_cli.c examples/cli_args.h $(BUILD_DIR)/libmalmoi.a
	$(CC) $(CPPFLAGS) $(CFLAGS) $< $(BUILD_DIR)/libmalmoi.a $(LDFLAGS) $(EXAMPLE_LDFLAGS) $(LDLIBS) -o $@
$(BUILD_DIR)/test_bridge$(EXEEXT): tests/test_bridge.c $(BUILD_DIR)/libmalmoi.a
	$(CC) $(CPPFLAGS) $(CFLAGS) $< $(BUILD_DIR)/libmalmoi.a $(LDFLAGS) $(LDLIBS) -o $@

.PHONY: ring-fixture bridge bridge-test
ring-fixture:
	$(PYTHON3) tools/make_ring_fixture.py --output build/fixtures/ring.mlm
bridge: $(BUILD_DIR)/bridge_cli$(EXEEXT)
bridge-test: ring-fixture $(BUILD_DIR)/test_bridge$(EXEEXT)
	MALMOI_DATA=build/fixtures/ring.mlm $(BUILD_DIR)/test_bridge$(EXEEXT)
$(BUILD_DIR)/refine.o: src/refine.c include/malmoi_refine.h $(HEADERS) | $(BUILD_DIR)
	$(CC) $(CPPFLAGS) $(CFLAGS) -c $< -o $@
$(BUILD_DIR)/test_refine$(EXEEXT): tests/test_refine.c $(BUILD_DIR)/libmalmoi.a
	$(CC) $(CPPFLAGS) $(CFLAGS) $< $(BUILD_DIR)/libmalmoi.a $(LDFLAGS) $(LDLIBS) -o $@

.PHONY: refine-test
refine-test: $(BUILD_DIR)/test_refine$(EXEEXT)
	$(BUILD_DIR)/test_refine$(EXEEXT)

$(BUILD_DIR)/python_search.o: src/internal/python_search.c src/internal/python_search.h $(HEADERS) | $(BUILD_DIR)
	$(CC) $(CPPFLAGS) $(CFLAGS) -c $< -o $@

$(BUILD_DIR)/test_python_search$(EXEEXT): tests/test_python_search.c $(BUILD_DIR)/libmalmoi.a
	$(CC) $(CPPFLAGS) $(CFLAGS) $< $(BUILD_DIR)/libmalmoi.a $(LDFLAGS) $(LDLIBS) -o $@
.PHONY: python-search-test
python-search-test: $(BUILD_DIR)/test_python_search$(EXEEXT)
	MALMOI_DATA=tests/fixtures/small.mlm MALMOI_PYTHON_EXECUTABLE=$(PYTHON3) MALMOI_PYTHON_WORKER=$(CURDIR)/tests/python_worker_stub.py $(BUILD_DIR)/test_python_search$(EXEEXT)

$(BUILD_DIR)/test_python_search_live$(EXEEXT): tests/test_python_search_live.c $(BUILD_DIR)/libmalmoi.a
	$(CC) $(CPPFLAGS) $(CFLAGS) $< $(BUILD_DIR)/libmalmoi.a $(LDFLAGS) $(LDLIBS) -o $@

$(BUILD_DIR)/native_lexical.o: src/internal/native_lexical.c src/internal/native_lexical.h $(HEADERS) | $(BUILD_DIR)
	$(CC) $(CPPFLAGS) $(CFLAGS) -c $< -o $@

$(BUILD_DIR)/test_native_index_live$(EXEEXT): tests/test_native_index_live.c $(BUILD_DIR)/libmalmoi.a
	$(CC) $(CPPFLAGS) $(CFLAGS) $< $(BUILD_DIR)/libmalmoi.a $(LDFLAGS) $(LDLIBS) -o $@

$(BUILD_DIR)/sha256.o: src/internal/sha256.c src/internal/sha256.h | $(BUILD_DIR)
	$(CC) $(CPPFLAGS) $(CFLAGS) -c $< -o $@
