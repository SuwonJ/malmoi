#ifndef MALMOI_PYTHON_SEARCH_H
#define MALMOI_PYTHON_SEARCH_H
#include "malmoi.h"
#include "vecdb.h"
typedef struct MalmoiPython MalmoiPython;
int malmoi_python_open(MalmoiPython **out, const VecDB *db);
void malmoi_python_close(MalmoiPython *p);
int malmoi_python_search(MalmoiPython *p, const char *query, MalmoiResult *out, size_t k, size_t *count);
#endif
