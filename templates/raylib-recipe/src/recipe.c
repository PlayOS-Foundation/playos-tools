/*
 * recipe.c — bounded strict JSON parser and game-recipe-v1 loader (Sprint 138).
 *
 * Standard C99; no external JSON library, fixed buffers, no heap allocation.
 *
 * SPDX-License-Identifier: MIT
 */
#include "recipe.h"

#include <math.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#define DOM_MAX_NODES 4096
#define DOM_STR_CAP   98304
#define PARSE_DEPTH   12

enum {
    N_OBJECT = 0,
    N_ARRAY,
    N_STRING,
    N_NUMBER,
    N_BOOL,
    N_NULL
};

typedef struct {
    unsigned char type;
    int key_off;
    int key_len;
    int first_child;
    int last_child;
    int next_sibling;
    int str_off;
    int str_len;
    double num;
} Node;

typedef struct {
    Node nodes[DOM_MAX_NODES];
    int node_count;
    char strpool[DOM_STR_CAP];
    int str_used;
    const char *src;
    size_t src_len;
    size_t pos;
    int failed;
    char err[192];
} Parser;

static Parser g_parser;
static char g_filebuf[RECIPE_MAX_FILE + 2];

static void pfail(Parser *p, const char *fmt, ...)
{
    va_list ap;
    if (p->failed)
        return;
    p->failed = 1;
    va_start(ap, fmt);
    vsnprintf(p->err, sizeof(p->err), fmt, ap);
    va_end(ap);
}

static int node_new(Parser *p, int type)
{
    int idx;
    if (p->node_count >= DOM_MAX_NODES) {
        pfail(p, "recipe JSON is too complex");
        return -1;
    }
    idx = p->node_count++;
    memset(&p->nodes[idx], 0, sizeof(Node));
    p->nodes[idx].type = (unsigned char)type;
    p->nodes[idx].first_child = -1;
    p->nodes[idx].last_child = -1;
    p->nodes[idx].next_sibling = -1;
    p->nodes[idx].key_off = -1;
    return idx;
}

static void node_append(Parser *p, int parent, int child)
{
    Node *pa = &p->nodes[parent];
    if (pa->last_child < 0) {
        pa->first_child = child;
    } else {
        p->nodes[pa->last_child].next_sibling = child;
    }
    pa->last_child = child;
}

static void skip_ws(Parser *p)
{
    while (p->pos < p->src_len) {
        char c = p->src[p->pos];
        if (c == ' ' || c == '\t' || c == '\n' || c == '\r')
            p->pos++;
        else
            break;
    }
}

static int hex_val(char c)
{
    if (c >= '0' && c <= '9') return c - '0';
    if (c >= 'a' && c <= 'f') return 10 + (c - 'a');
    if (c >= 'A' && c <= 'F') return 10 + (c - 'A');
    return -1;
}

static int parse_hex4(Parser *p, unsigned *out)
{
    unsigned v = 0;
    int i;
    if (p->pos + 4 > p->src_len) {
        pfail(p, "truncated \\u escape");
        return -1;
    }
    for (i = 0; i < 4; i++) {
        int h = hex_val(p->src[p->pos + (size_t)i]);
        if (h < 0) {
            pfail(p, "invalid \\u escape");
            return -1;
        }
        v = (v << 4) | (unsigned)h;
    }
    p->pos += 4;
    *out = v;
    return 0;
}

static int str_put(Parser *p, const char *bytes, size_t n)
{
    if (n > (size_t)(DOM_STR_CAP - p->str_used - 1)) {
        pfail(p, "recipe strings exceed bounds");
        return -1;
    }
    memcpy(p->strpool + p->str_used, bytes, n);
    p->str_used += (int)n;
    p->strpool[p->str_used] = '\0';
    return 0;
}

static int parse_string_data(Parser *p, int *out_off, int *out_len)
{
    int off;
    if (p->pos >= p->src_len || p->src[p->pos] != '"') {
        pfail(p, "expected string");
        return -1;
    }
    p->pos++;
    off = p->str_used;
    while (p->pos < p->src_len) {
        unsigned char c = (unsigned char)p->src[p->pos++];
        if (c == '"') {
            if (p->str_used + 1 > DOM_STR_CAP) {
                pfail(p, "recipe strings exceed bounds");
                return -1;
            }
            p->strpool[p->str_used] = '\0';
            p->str_used++;
            *out_off = off;
            *out_len = p->str_used - off - 1;
            return 0;
        }
        if (c < 0x20) {
            pfail(p, "control character in string");
            return -1;
        }
        if (c == '\\') {
            char esc;
            if (p->pos >= p->src_len) {
                pfail(p, "truncated escape");
                return -1;
            }
            esc = p->src[p->pos++];
            switch (esc) {
            case '"':  if (str_put(p, "\"", 1) < 0) return -1; break;
            case '\\': if (str_put(p, "\\", 1) < 0) return -1; break;
            case '/':  if (str_put(p, "/", 1) < 0) return -1; break;
            case 'b':  if (str_put(p, "\b", 1) < 0) return -1; break;
            case 'f':  if (str_put(p, "\f", 1) < 0) return -1; break;
            case 'n':  if (str_put(p, "\n", 1) < 0) return -1; break;
            case 'r':  if (str_put(p, "\r", 1) < 0) return -1; break;
            case 't':  if (str_put(p, "\t", 1) < 0) return -1; break;
            case 'u': {
                unsigned cp;
                char utf[4];
                size_t un;
                if (parse_hex4(p, &cp) < 0)
                    return -1;
                if (cp >= 0xD800u && cp <= 0xDBFFu) {
                    unsigned low;
                    if (p->pos + 2 > p->src_len || p->src[p->pos] != '\\'
                            || p->src[p->pos + 1] != 'u') {
                        pfail(p, "unpaired surrogate in string");
                        return -1;
                    }
                    p->pos += 2;
                    if (parse_hex4(p, &low) < 0)
                        return -1;
                    if (low < 0xDC00u || low > 0xDFFFu) {
                        pfail(p, "invalid surrogate pair");
                        return -1;
                    }
                    cp = 0x10000u + ((cp - 0xD800u) << 10)
                        + (low - 0xDC00u);
                } else if (cp >= 0xDC00u && cp <= 0xDFFFu) {
                    pfail(p, "unpaired surrogate in string");
                    return -1;
                }
                if (cp < 0x80u) {
                    utf[0] = (char)cp; un = 1;
                } else if (cp < 0x800u) {
                    utf[0] = (char)(0xC0u | (cp >> 6));
                    utf[1] = (char)(0x80u | (cp & 0x3Fu));
                    un = 2;
                } else if (cp < 0x10000u) {
                    utf[0] = (char)(0xE0u | (cp >> 12));
                    utf[1] = (char)(0x80u | ((cp >> 6) & 0x3Fu));
                    utf[2] = (char)(0x80u | (cp & 0x3Fu));
                    un = 3;
                } else {
                    utf[0] = (char)(0xF0u | (cp >> 18));
                    utf[1] = (char)(0x80u | ((cp >> 12) & 0x3Fu));
                    utf[2] = (char)(0x80u | ((cp >> 6) & 0x3Fu));
                    utf[3] = (char)(0x80u | (cp & 0x3Fu));
                    un = 4;
                }
                if (str_put(p, utf, un) < 0)
                    return -1;
                break;
            }
            default:
                pfail(p, "invalid escape in string");
                return -1;
            }
            continue;
        }
        if (str_put(p, (const char *)&c, 1) < 0)
            return -1;
    }
    pfail(p, "unterminated string");
    return -1;
}

static int parse_number(Parser *p, double *out_val)
{
    char tmp[64];
    size_t n = 0;
    double val;
    char *end = NULL;

    if (p->pos < p->src_len && p->src[p->pos] == '-') {
        if (n + 1 < sizeof(tmp)) tmp[n++] = p->src[p->pos];
        p->pos++;
    }
    if (p->pos >= p->src_len) {
        pfail(p, "truncated number");
        return -1;
    }
    if (p->src[p->pos] == '0') {
        if (n + 1 < sizeof(tmp)) tmp[n++] = '0';
        p->pos++;
    } else if (p->src[p->pos] >= '1' && p->src[p->pos] <= '9') {
        while (p->pos < p->src_len && p->src[p->pos] >= '0'
                && p->src[p->pos] <= '9') {
            if (n + 1 >= sizeof(tmp)) { pfail(p, "number too long"); return -1; }
            tmp[n++] = p->src[p->pos++];
        }
    } else {
        pfail(p, "invalid number");
        return -1;
    }
    if (p->pos < p->src_len && p->src[p->pos] == '.') {
        if (n + 1 + 1 >= sizeof(tmp)) { pfail(p, "number too long"); return -1; }
        tmp[n++] = p->src[p->pos++];
        if (p->pos >= p->src_len || p->src[p->pos] < '0'
                || p->src[p->pos] > '9') {
            pfail(p, "invalid number fraction");
            return -1;
        }
        while (p->pos < p->src_len && p->src[p->pos] >= '0'
                && p->src[p->pos] <= '9') {
            if (n + 1 >= sizeof(tmp)) { pfail(p, "number too long"); return -1; }
            tmp[n++] = p->src[p->pos++];
        }
    }
    if (p->pos < p->src_len && (p->src[p->pos] == 'e'
            || p->src[p->pos] == 'E')) {
        if (n + 2 >= sizeof(tmp)) { pfail(p, "number too long"); return -1; }
        tmp[n++] = p->src[p->pos++];
        if (p->pos < p->src_len && (p->src[p->pos] == '+'
                || p->src[p->pos] == '-')) {
            if (n + 1 >= sizeof(tmp)) { pfail(p, "number too long"); return -1; }
            tmp[n++] = p->src[p->pos++];
        }
        if (p->pos >= p->src_len || p->src[p->pos] < '0'
                || p->src[p->pos] > '9') {
            pfail(p, "invalid number exponent");
            return -1;
        }
        while (p->pos < p->src_len && p->src[p->pos] >= '0'
                && p->src[p->pos] <= '9') {
            if (n + 1 >= sizeof(tmp)) { pfail(p, "number too long"); return -1; }
            tmp[n++] = p->src[p->pos++];
        }
    }
    tmp[n] = '\0';
    val = strtod(tmp, &end);
    if (end == tmp || *end != '\0' || !isfinite(val)) {
        pfail(p, "invalid number");
        return -1;
    }
    *out_val = val;
    return 0;
}

static int parse_value(Parser *p, int depth, int key_off, int key_len);

static int dup_key(Parser *p, int obj, const char *key, int len)
{
    int c = p->nodes[obj].first_child;
    while (c >= 0) {
        Node *n = &p->nodes[c];
        if (n->key_off >= 0 && n->key_len == len
                && memcmp(p->strpool + n->key_off, key, (size_t)len) == 0)
            return 1;
        c = n->next_sibling;
    }
    return 0;
}

static int parse_object(Parser *p, int depth, int key_off, int key_len)
{
    int obj = node_new(p, N_OBJECT);
    if (obj < 0)
        return -1;
    p->nodes[obj].key_off = key_off;
    p->nodes[obj].key_len = key_len;
    p->pos++;
    skip_ws(p);
    if (p->pos < p->src_len && p->src[p->pos] == '}') {
        p->pos++;
        return obj;
    }
    for (;;) {
        int koff = 0, klen = 0;
        int child;
        skip_ws(p);
        if (p->pos >= p->src_len || p->src[p->pos] != '"') {
            pfail(p, "expected object key");
            return -1;
        }
        if (parse_string_data(p, &koff, &klen) < 0)
            return -1;
        if (dup_key(p, obj, p->strpool + koff, klen)) {
            pfail(p, "duplicate key in recipe object");
            return -1;
        }
        skip_ws(p);
        if (p->pos >= p->src_len || p->src[p->pos] != ':') {
            pfail(p, "expected ':' after object key");
            return -1;
        }
        p->pos++;
        skip_ws(p);
        child = parse_value(p, depth + 1, koff, klen);
        if (child < 0)
            return -1;
        node_append(p, obj, child);
        skip_ws(p);
        if (p->pos >= p->src_len) {
            pfail(p, "unterminated object");
            return -1;
        }
        if (p->src[p->pos] == ',') {
            p->pos++;
            continue;
        }
        if (p->src[p->pos] == '}') {
            p->pos++;
            return obj;
        }
        pfail(p, "expected ',' or '}' in object");
        return -1;
    }
}

static int parse_array(Parser *p, int depth, int key_off, int key_len)
{
    int arr = node_new(p, N_ARRAY);
    if (arr < 0)
        return -1;
    p->nodes[arr].key_off = key_off;
    p->nodes[arr].key_len = key_len;
    p->pos++;
    skip_ws(p);
    if (p->pos < p->src_len && p->src[p->pos] == ']') {
        p->pos++;
        return arr;
    }
    for (;;) {
        int child;
        skip_ws(p);
        child = parse_value(p, depth + 1, -1, 0);
        if (child < 0)
            return -1;
        node_append(p, arr, child);
        skip_ws(p);
        if (p->pos >= p->src_len) {
            pfail(p, "unterminated array");
            return -1;
        }
        if (p->src[p->pos] == ',') {
            p->pos++;
            continue;
        }
        if (p->src[p->pos] == ']') {
            p->pos++;
            return arr;
        }
        pfail(p, "expected ',' or ']' in array");
        return -1;
    }
}

static int parse_value(Parser *p, int depth, int key_off, int key_len)
{
    char c;
    if (depth > PARSE_DEPTH) {
        pfail(p, "recipe JSON is nested too deeply");
        return -1;
    }
    skip_ws(p);
    if (p->pos >= p->src_len) {
        pfail(p, "unexpected end of recipe JSON");
        return -1;
    }
    c = p->src[p->pos];
    if (c == '{')
        return parse_object(p, depth, key_off, key_len);
    if (c == '[')
        return parse_array(p, depth, key_off, key_len);
    if (c == '"') {
        int off = 0, len = 0, idx = node_new(p, N_STRING);
        if (idx < 0)
            return -1;
        p->nodes[idx].key_off = key_off;
        p->nodes[idx].key_len = key_len;
        if (parse_string_data(p, &off, &len) < 0)
            return -1;
        p->nodes[idx].str_off = off;
        p->nodes[idx].str_len = len;
        return idx;
    }
    if (c == '-' || (c >= '0' && c <= '9')) {
        int idx = node_new(p, N_NUMBER);
        double val = 0.0;
        if (idx < 0)
            return -1;
        p->nodes[idx].key_off = key_off;
        p->nodes[idx].key_len = key_len;
        if (parse_number(p, &val) < 0)
            return -1;
        p->nodes[idx].num = val;
        return idx;
    }
    if (p->src_len - p->pos >= 4
            && memcmp(p->src + p->pos, "true", 4) == 0) {
        int idx = node_new(p, N_BOOL);
        if (idx < 0) return -1;
        p->nodes[idx].key_off = key_off;
        p->nodes[idx].key_len = key_len;
        p->nodes[idx].num = 1.0;
        p->pos += 4;
        return idx;
    }
    if (p->src_len - p->pos >= 5
            && memcmp(p->src + p->pos, "false", 5) == 0) {
        int idx = node_new(p, N_BOOL);
        if (idx < 0) return -1;
        p->nodes[idx].key_off = key_off;
        p->nodes[idx].key_len = key_len;
        p->nodes[idx].num = 0.0;
        p->pos += 5;
        return idx;
    }
    if (p->src_len - p->pos >= 4
            && memcmp(p->src + p->pos, "null", 4) == 0) {
        int idx = node_new(p, N_NULL);
        if (idx < 0) return -1;
        p->nodes[idx].key_off = key_off;
        p->nodes[idx].key_len = key_len;
        p->pos += 4;
        return idx;
    }
    pfail(p, "unexpected character in recipe JSON");
    return -1;
}

/* ── semantic validation ─────────────────────────────────────────────────── */

typedef struct {
    char *err;
    size_t err_size;
    int failed;
} Ectx;

static void efail(Ectx *e, const char *fmt, ...)
{
    va_list ap;
    if (e->failed)
        return;
    e->failed = 1;
    va_start(ap, fmt);
    vsnprintf(e->err, e->err_size, fmt, ap);
    va_end(ap);
}

static const char *node_key(Parser *p, int idx)
{
    if (p->nodes[idx].key_off < 0)
        return "";
    return p->strpool + p->nodes[idx].key_off;
}

static int obj_get(Parser *p, int obj, const char *key)
{
    int c = p->nodes[obj].first_child;
    while (c >= 0) {
        if (strcmp(node_key(p, c), key) == 0)
            return c;
        c = p->nodes[c].next_sibling;
    }
    return -1;
}

static int check_keys(Parser *p, int obj, const char *const *allowed, int n,
                      Ectx *e, const char *where)
{
    int c = p->nodes[obj].first_child;
    while (c >= 0) {
        const char *k = node_key(p, c);
        int i, ok = 0;
        for (i = 0; i < n; i++) {
            if (strcmp(k, allowed[i]) == 0) {
                ok = 1;
                break;
            }
        }
        if (!ok) {
            efail(e, "unknown field in %s: %s", where, k);
            return -1;
        }
        c = p->nodes[c].next_sibling;
    }
    return 0;
}

static int get_string(Parser *p, int node, const char *field, char *out,
                      size_t cap, int min_len, int max_len, Ectx *e)
{
    int len;
    if (node < 0) {
        efail(e, "missing required field: %s", field);
        return -1;
    }
    if (p->nodes[node].type != N_STRING) {
        efail(e, "%s must be a string", field);
        return -1;
    }
    len = p->nodes[node].str_len;
    if (len < min_len || len > max_len) {
        efail(e, "%s length must be %d..%d", field, min_len, max_len);
        return -1;
    }
    if ((size_t)len + 1 > cap) {
        efail(e, "%s is too long", field);
        return -1;
    }
    memcpy(out, p->strpool + p->nodes[node].str_off, (size_t)len);
    out[len] = '\0';
    return 0;
}

static int get_number(Parser *p, int node, const char *field, double lo,
                      double hi, double *out, Ectx *e)
{
    double v;
    if (node < 0) {
        efail(e, "missing required field: %s", field);
        return -1;
    }
    if (p->nodes[node].type != N_NUMBER) {
        efail(e, "%s must be a number", field);
        return -1;
    }
    v = p->nodes[node].num;
    if (v < lo || v > hi) {
        efail(e, "%s must be %.6g..%.6g", field, lo, hi);
        return -1;
    }
    *out = v;
    return 0;
}

static int get_int(Parser *p, int node, const char *field, int lo, int hi,
                   int *out, Ectx *e)
{
    double v;
    if (get_number(p, node, field, (double)lo, (double)hi, &v, e) < 0)
        return -1;
    if (floor(v) != v) {
        efail(e, "%s must be an integer", field);
        return -1;
    }
    *out = (int)v;
    return 0;
}

static int valid_slug(const char *s, size_t max_len)
{
    size_t n = strlen(s), i;
    if (n < 1 || n > max_len)
        return 0;
    if (!((s[0] >= 'a' && s[0] <= 'z') || (s[0] >= '0' && s[0] <= '9')))
        return 0;
    for (i = 1; i < n; i++) {
        char c = s[i];
        if (!((c >= 'a' && c <= 'z') || (c >= '0' && c <= '9') || c == '-'))
            return 0;
    }
    return 1;
}

static int valid_version(const char *s)
{
    int part = 0, digits = 0;
    const char *q = s;
    for (; *q; q++) {
        if (*q >= '0' && *q <= '9') {
            digits++;
        } else if (*q == '.') {
            if (digits == 0 || part >= 2)
                return 0;
            part++;
            digits = 0;
        } else {
            return 0;
        }
    }
    return part == 2 && digits > 0;
}

static int parse_color_str(const char *s, RecipeColor *out)
{
    size_t i;
    unsigned v = 0;
    if (strlen(s) != 7 || s[0] != '#')
        return -1;
    for (i = 1; i < 7; i++) {
        int h = hex_val(s[i]);
        if (h < 0)
            return -1;
        v = (v << 4) | (unsigned)h;
    }
    out->r = (unsigned char)((v >> 16) & 0xFFu);
    out->g = (unsigned char)((v >> 8) & 0xFFu);
    out->b = (unsigned char)(v & 0xFFu);
    return 0;
}

static int safe_rel_path(const char *s, const char *ext)
{
    const char *p = s;
    size_t n = strlen(s);
    size_t extlen = strlen(ext);
    if (n < 5 || n >= RECIPE_NAME_MAX || s[0] == '/' || s[0] == '\\')
        return 0;
    if (strchr(s, '\\') != NULL)
        return 0;
    if (n < extlen || strcmp(s + n - extlen, ext) != 0)
        return 0;
    while (*p) {
        const char *slash = strchr(p, '/');
        size_t clen = slash ? (size_t)(slash - p) : strlen(p);
        if (clen == 0)
            return 0;
        if (clen == 1 && p[0] == '.')
            return 0;
        if (clen == 2 && p[0] == '.' && p[1] == '.')
            return 0;
        if (!slash)
            break;
        p = slash + 1;
    }
    return 1;
}

static int get_asset_path(Parser *p, int node, const char *field,
                          const char *ext, char *out, size_t cap, Ectx *e)
{
    if (get_string(p, node, field, out, cap, 1, RECIPE_NAME_MAX - 1, e) < 0)
        return -1;
    if (!safe_rel_path(out, ext)) {
        efail(e, "%s must be a safe project-relative %s path", field, ext);
        return -1;
    }
    if (access(out, R_OK) != 0) {
        efail(e, "%s file not found: %s", field, out);
        return -1;
    }
    return 0;
}

static const char *const TOP_KEYS[] = {
    "schema", "id", "title", "genre", "version", "palette", "player",
    "entities", "levels", "rules", "audio"
};
static const char *const PALETTE_KEYS[] = {"bg", "fg", "accent", "danger"};
static const char *const PLAYER_KEYS[] = {
    "sprite", "movement", "speed", "lives", "fire", "fire_interval_s", "size"
};
static const char *const ENTITY_KEYS[] = {
    "id", "kind", "behavior", "sprite", "size", "speed", "hits", "score"
};
static const char *const LEVEL_KEYS[] = {"id", "spawns"};
static const char *const SPAWN_KEYS[] = {
    "entity", "pattern", "count", "interval_s", "delay_s", "cols", "rows"
};
static const char *const RULE_KEYS[] = {"objective", "duration_s", "target_score"};
static const char *const AUDIO_KEYS[] = {"shoot", "hit", "pickup"};

static int require_keys(Parser *p, int obj, const char *const *keys, int n,
                        Ectx *e)
{
    int i;
    for (i = 0; i < n; i++) {
        if (obj_get(p, obj, keys[i]) < 0) {
            efail(e, "missing required field: %s", keys[i]);
            return -1;
        }
    }
    return 0;
}

static int parse_entity(Parser *p, Recipe *r, int node, int idx, Ectx *e)
{
    RecipeEntityDef *d = &r->entities[idx];
    int c;
    const char *matrix_ok = NULL;
    if (p->nodes[node].type != N_OBJECT) {
        efail(e, "entities[%d] must be an object", idx);
        return -1;
    }
    if (check_keys(p, node, ENTITY_KEYS,
                   (int)(sizeof(ENTITY_KEYS) / sizeof(ENTITY_KEYS[0])),
                   e, "entity") < 0)
        return -1;
    if (require_keys(p, node, ENTITY_KEYS, 6, e) < 0)
        return -1;
    if (get_string(p, obj_get(p, node, "id"), "entity.id", d->id,
                   sizeof(d->id), 1, 32, e) < 0)
        return -1;
    if (!valid_slug(d->id, 32)) {
        efail(e, "entity.id is not a valid slug: %s", d->id);
        return -1;
    }
    for (c = 0; c < idx; c++) {
        if (strcmp(r->entities[c].id, d->id) == 0) {
            efail(e, "duplicate entity id: %s", d->id);
            return -1;
        }
    }
    {
        char kbuf[24], bbuf[24];
        if (get_string(p, obj_get(p, node, "kind"), "entity.kind",
                       kbuf, sizeof(kbuf), 1, 23, e) < 0)
            return -1;
        if (get_string(p, obj_get(p, node, "behavior"), "entity.behavior",
                       bbuf, sizeof(bbuf), 1, 23, e) < 0)
            return -1;
        if (strcmp(kbuf, "enemy") == 0) d->kind = RECIPE_KIND_ENEMY;
        else if (strcmp(kbuf, "hazard") == 0) d->kind = RECIPE_KIND_HAZARD;
        else if (strcmp(kbuf, "collectible") == 0) d->kind = RECIPE_KIND_COLLECTIBLE;
        else if (strcmp(kbuf, "brick") == 0) d->kind = RECIPE_KIND_BRICK;
        else if (strcmp(kbuf, "ball") == 0) d->kind = RECIPE_KIND_BALL;
        else { efail(e, "unknown entity kind: %s", kbuf); return -1; }
        if (strcmp(bbuf, "static") == 0) d->behavior = RECIPE_BEH_STATIC;
        else if (strcmp(bbuf, "patrol") == 0) d->behavior = RECIPE_BEH_PATROL;
        else if (strcmp(bbuf, "drift") == 0) d->behavior = RECIPE_BEH_DRIFT;
        else if (strcmp(bbuf, "chase") == 0) d->behavior = RECIPE_BEH_CHASE;
        else if (strcmp(bbuf, "shoot") == 0) d->behavior = RECIPE_BEH_SHOOT;
        else if (strcmp(bbuf, "bounce") == 0) d->behavior = RECIPE_BEH_BOUNCE;
        else { efail(e, "unknown entity behavior: %s", bbuf); return -1; }
    }
    switch (d->behavior) {
    case RECIPE_BEH_STATIC:
        matrix_ok = (d->kind == RECIPE_KIND_ENEMY || d->kind == RECIPE_KIND_HAZARD
                     || d->kind == RECIPE_KIND_COLLECTIBLE
                     || d->kind == RECIPE_KIND_BRICK) ? "ok" : NULL;
        break;
    case RECIPE_BEH_PATROL:
    case RECIPE_BEH_CHASE:
        matrix_ok = (d->kind == RECIPE_KIND_ENEMY
                     || d->kind == RECIPE_KIND_HAZARD) ? "ok" : NULL;
        break;
    case RECIPE_BEH_DRIFT:
        matrix_ok = (d->kind == RECIPE_KIND_ENEMY || d->kind == RECIPE_KIND_HAZARD
                     || d->kind == RECIPE_KIND_COLLECTIBLE) ? "ok" : NULL;
        break;
    case RECIPE_BEH_SHOOT:
        matrix_ok = (d->kind == RECIPE_KIND_ENEMY) ? "ok" : NULL;
        break;
    case RECIPE_BEH_BOUNCE:
        matrix_ok = (d->kind == RECIPE_KIND_BALL) ? "ok" : NULL;
        break;
    default:
        matrix_ok = NULL;
        break;
    }
    if (matrix_ok == NULL) {
        efail(e, "entity behavior is not allowed for its kind");
        return -1;
    }
    if (get_asset_path(p, obj_get(p, node, "sprite"), "entity.sprite", ".png",
                       d->sprite, sizeof(d->sprite), e) < 0)
        return -1;
    {
        double v = 0;
        if (get_number(p, obj_get(p, node, "size"), "entity.size", 8, 128,
                       &v, e) < 0)
            return -1;
        d->size = (float)v;
    }
    {
        double v = 0;
        if (get_number(p, obj_get(p, node, "speed"), "entity.speed", 0, 600,
                       &v, e) < 0)
            return -1;
        d->speed = (float)v;
    }
    d->hits = 1;
    d->score = 0;
    if (obj_get(p, node, "hits") >= 0) {
        if (get_int(p, obj_get(p, node, "hits"), "entity.hits", 1, 10,
                    &d->hits, e) < 0)
            return -1;
    }
    if (obj_get(p, node, "score") >= 0) {
        if (get_int(p, obj_get(p, node, "score"), "entity.score", 0, 10000,
                    &d->score, e) < 0)
            return -1;
    }
    return 0;
}

static int find_entity(Recipe *r, const char *id)
{
    int i;
    for (i = 0; i < r->entity_count; i++) {
        if (strcmp(r->entities[i].id, id) == 0)
            return i;
    }
    return -1;
}

static int parse_level(Parser *p, Recipe *r, int node, int idx, Ectx *e)
{
    RecipeLevel *lvl = &r->levels[idx];
    int spawns_node, c;
    int spawn_idx = 0;
    if (p->nodes[node].type != N_OBJECT) {
        efail(e, "levels[%d] must be an object", idx);
        return -1;
    }
    if (check_keys(p, node, LEVEL_KEYS,
                   (int)(sizeof(LEVEL_KEYS) / sizeof(LEVEL_KEYS[0])),
                   e, "level") < 0)
        return -1;
    if (require_keys(p, node, LEVEL_KEYS, 2, e) < 0)
        return -1;
    if (get_string(p, obj_get(p, node, "id"), "level.id", lvl->id,
                   sizeof(lvl->id), 1, 32, e) < 0)
        return -1;
    if (!valid_slug(lvl->id, 32)) {
        efail(e, "level.id is not a valid slug: %s", lvl->id);
        return -1;
    }
    for (c = 0; c < idx; c++) {
        if (strcmp(r->levels[c].id, lvl->id) == 0) {
            efail(e, "duplicate level id: %s", lvl->id);
            return -1;
        }
    }
    spawns_node = obj_get(p, node, "spawns");
    if (p->nodes[spawns_node].type != N_ARRAY) {
        efail(e, "level.spawns must be an array");
        return -1;
    }
    for (c = p->nodes[spawns_node].first_child; c >= 0;
         c = p->nodes[c].next_sibling) {
        RecipeSpawn *sp;
        char eid[RECIPE_ID_MAX], pat[16];
        int ent_idx, count, grid;
        if (spawn_idx >= RECIPE_MAX_SPAWNS) {
            efail(e, "level has more than %d spawns", RECIPE_MAX_SPAWNS);
            return -1;
        }
        sp = &lvl->spawns[spawn_idx];
        memset(sp, 0, sizeof(*sp));
        if (p->nodes[c].type != N_OBJECT) {
            efail(e, "spawn must be an object");
            return -1;
        }
        if (check_keys(p, c, SPAWN_KEYS,
                       (int)(sizeof(SPAWN_KEYS) / sizeof(SPAWN_KEYS[0])),
                       e, "spawn") < 0)
            return -1;
        if (require_keys(p, c, SPAWN_KEYS, 3, e) < 0)
            return -1;
        if (get_string(p, obj_get(p, c, "entity"), "spawn.entity", eid,
                       sizeof(eid), 1, 32, e) < 0)
            return -1;
        ent_idx = find_entity(r, eid);
        if (ent_idx < 0) {
            efail(e, "spawn references unknown entity: %s", eid);
            return -1;
        }
        sp->entity_idx = ent_idx;
        if (get_string(p, obj_get(p, c, "pattern"), "spawn.pattern", pat,
                       sizeof(pat), 1, 15, e) < 0)
            return -1;
        if (strcmp(pat, "top") == 0) sp->pattern = RECIPE_PATTERN_TOP;
        else if (strcmp(pat, "sides") == 0) sp->pattern = RECIPE_PATTERN_SIDES;
        else if (strcmp(pat, "random") == 0) sp->pattern = RECIPE_PATTERN_RANDOM;
        else if (strcmp(pat, "grid") == 0) sp->pattern = RECIPE_PATTERN_GRID;
        else { efail(e, "unknown spawn pattern: %s", pat); return -1; }
        if (get_int(p, obj_get(p, c, "count"), "spawn.count", 1, 64,
                    &count, e) < 0)
            return -1;
        sp->count = count;
        sp->interval = 1.0f;
        sp->delay = 0.0f;
        if (obj_get(p, c, "interval_s") >= 0) {
            double v = 0;
            if (get_number(p, obj_get(p, c, "interval_s"), "spawn.interval_s",
                           0.1, 10.0, &v, e) < 0)
                return -1;
            sp->interval = (float)v;
        }
        if (obj_get(p, c, "delay_s") >= 0) {
            double v = 0;
            if (get_number(p, obj_get(p, c, "delay_s"), "spawn.delay_s",
                           0.0, 300.0, &v, e) < 0)
                return -1;
            sp->delay = (float)v;
        }
        grid = (sp->pattern == RECIPE_PATTERN_GRID);
        if (grid) {
            if (get_int(p, obj_get(p, c, "cols"), "spawn.cols", 1, 16,
                        &sp->cols, e) < 0)
                return -1;
            if (get_int(p, obj_get(p, c, "rows"), "spawn.rows", 1, 8,
                        &sp->rows, e) < 0)
                return -1;
            if (sp->cols * sp->rows != sp->count) {
                efail(e, "spawn.count must equal cols*rows for grid");
                return -1;
            }
        } else {
            if (obj_get(p, c, "cols") >= 0 || obj_get(p, c, "rows") >= 0) {
                efail(e, "spawn.cols/rows are only allowed for grid pattern");
                return -1;
            }
        }
        spawn_idx++;
    }
    lvl->spawn_count = spawn_idx;
    return 0;
}

static int parse_recipe(Parser *p, Recipe *r, Ectx *e)
{
    int root = 0;
    int node;
    int i;

    if (p->node_count == 0 || p->nodes[root].type != N_OBJECT) {
        efail(e, "recipe must be a JSON object");
        return -1;
    }
    if (check_keys(p, root, TOP_KEYS,
                   (int)(sizeof(TOP_KEYS) / sizeof(TOP_KEYS[0])),
                   e, "recipe") < 0)
        return -1;
    if (require_keys(p, root, TOP_KEYS, 10, e) < 0)
        return -1;

    {
        char sbuf[32];
        if (get_string(p, obj_get(p, root, "schema"), "schema", sbuf,
                       sizeof(sbuf), 1, 31, e) < 0)
            return -1;
        if (strcmp(sbuf, "game-recipe-v1") != 0) {
            efail(e, "schema must be game-recipe-v1");
            return -1;
        }
    }
    if (get_string(p, obj_get(p, root, "id"), "id", r->id, sizeof(r->id),
                   1, 32, e) < 0)
        return -1;
    if (!valid_slug(r->id, 32)) {
        efail(e, "id is not a valid slug");
        return -1;
    }
    if (get_string(p, obj_get(p, root, "title"), "title", r->title,
                   sizeof(r->title), 1, 80, e) < 0)
        return -1;
    if (get_string(p, obj_get(p, root, "genre"), "genre", r->genre,
                   sizeof(r->genre), 1, 24, e) < 0)
        return -1;
    if (!valid_slug(r->genre, 24)) {
        efail(e, "genre is not a valid slug");
        return -1;
    }
    if (get_string(p, obj_get(p, root, "version"), "version", r->version,
                   sizeof(r->version), 1, 16, e) < 0)
        return -1;
    if (!valid_version(r->version)) {
        efail(e, "version must be N.N.N");
        return -1;
    }

    /* palette */
    node = obj_get(p, root, "palette");
    if (p->nodes[node].type != N_OBJECT) {
        efail(e, "palette must be an object");
        return -1;
    }
    if (check_keys(p, node, PALETTE_KEYS,
                   (int)(sizeof(PALETTE_KEYS) / sizeof(PALETTE_KEYS[0])),
                   e, "palette") < 0)
        return -1;
    if (require_keys(p, node, PALETTE_KEYS, 3, e) < 0)
        return -1;
    {
        char cbuf[16];
        RecipeColor *cols[4];
        const char *names[4] = {"bg", "fg", "accent", "danger"};
        int nn = 4;
        cols[0] = &r->bg; cols[1] = &r->fg;
        cols[2] = &r->accent; cols[3] = &r->danger;
        for (i = 0; i < nn; i++) {
            int cn = obj_get(p, node, names[i]);
            if (cn < 0) {
                if (i == 3) {
                    r->danger = r->accent;
                    continue;
                }
                efail(e, "missing palette.%s", names[i]);
                return -1;
            }
            if (get_string(p, cn, names[i], cbuf, sizeof(cbuf), 7, 7, e) < 0)
                return -1;
            if (parse_color_str(cbuf, cols[i]) < 0) {
                efail(e, "palette.%s must be #RRGGBB", names[i]);
                return -1;
            }
        }
    }

    /* player */
    node = obj_get(p, root, "player");
    if (p->nodes[node].type != N_OBJECT) {
        efail(e, "player must be an object");
        return -1;
    }
    if (check_keys(p, node, PLAYER_KEYS,
                   (int)(sizeof(PLAYER_KEYS) / sizeof(PLAYER_KEYS[0])),
                   e, "player") < 0)
        return -1;
    if (require_keys(p, node, PLAYER_KEYS, 5, e) < 0)
        return -1;
    if (get_asset_path(p, obj_get(p, node, "sprite"), "player.sprite", ".png",
                       r->player.sprite, sizeof(r->player.sprite), e) < 0)
        return -1;
    {
        char mbuf[16];
        double v = 0;
        if (get_string(p, obj_get(p, node, "movement"), "player.movement",
                       mbuf, sizeof(mbuf), 1, 15, e) < 0)
            return -1;
        if (strcmp(mbuf, "free") == 0) r->player.movement = RECIPE_MOVE_FREE;
        else if (strcmp(mbuf, "horizontal") == 0)
            r->player.movement = RECIPE_MOVE_HORIZONTAL;
        else { efail(e, "player.movement must be free or horizontal"); return -1; }
        if (get_number(p, obj_get(p, node, "speed"), "player.speed", 40, 400,
                       &v, e) < 0)
            return -1;
        r->player.speed = (float)v;
        if (get_int(p, obj_get(p, node, "lives"), "player.lives", 1, 9,
                    &r->player.lives, e) < 0)
            return -1;
        if (get_string(p, obj_get(p, node, "fire"), "player.fire", mbuf,
                       sizeof(mbuf), 1, 15, e) < 0)
            return -1;
        if (strcmp(mbuf, "none") == 0) r->player.fire = RECIPE_FIRE_NONE;
        else if (strcmp(mbuf, "bullet") == 0) r->player.fire = RECIPE_FIRE_BULLET;
        else { efail(e, "player.fire must be none or bullet"); return -1; }
        r->player.fire_interval = 0.25f;
        if (obj_get(p, node, "fire_interval_s") >= 0) {
            if (get_number(p, obj_get(p, node, "fire_interval_s"),
                           "player.fire_interval_s", 0.05, 3.0, &v, e) < 0)
                return -1;
            r->player.fire_interval = (float)v;
        }
        r->player.size = 32.0f;
        if (obj_get(p, node, "size") >= 0) {
            if (get_number(p, obj_get(p, node, "size"), "player.size",
                           8, 128, &v, e) < 0)
                return -1;
            r->player.size = (float)v;
        }
    }

    /* entities */
    node = obj_get(p, root, "entities");
    if (p->nodes[node].type != N_ARRAY) {
        efail(e, "entities must be an array");
        return -1;
    }
    i = 0;
    {
        int c;
        for (c = p->nodes[node].first_child; c >= 0;
             c = p->nodes[c].next_sibling) {
            if (i >= RECIPE_MAX_ENTITIES) {
                efail(e, "too many entities (max %d)", RECIPE_MAX_ENTITIES);
                return -1;
            }
            if (parse_entity(p, r, c, i, e) < 0)
                return -1;
            i++;
        }
    }
    if (i < 1) {
        efail(e, "entities must contain at least one entity");
        return -1;
    }
    r->entity_count = i;

    /* levels */
    node = obj_get(p, root, "levels");
    if (p->nodes[node].type != N_ARRAY) {
        efail(e, "levels must be an array");
        return -1;
    }
    i = 0;
    {
        int c;
        for (c = p->nodes[node].first_child; c >= 0;
             c = p->nodes[c].next_sibling) {
            if (i >= RECIPE_MAX_LEVELS) {
                efail(e, "too many levels (max %d)", RECIPE_MAX_LEVELS);
                return -1;
            }
            if (parse_level(p, r, c, i, e) < 0)
                return -1;
            i++;
        }
    }
    if (i < 1) {
        efail(e, "levels must contain at least one level");
        return -1;
    }
    r->level_count = i;

    /* rules */
    node = obj_get(p, root, "rules");
    if (p->nodes[node].type != N_OBJECT) {
        efail(e, "rules must be an object");
        return -1;
    }
    if (check_keys(p, node, RULE_KEYS,
                   (int)(sizeof(RULE_KEYS) / sizeof(RULE_KEYS[0])),
                   e, "rules") < 0)
        return -1;
    if (require_keys(p, node, RULE_KEYS, 1, e) < 0)
        return -1;
    {
        char obuf[16];
        if (get_string(p, obj_get(p, node, "objective"), "rules.objective",
                       obuf, sizeof(obuf), 1, 15, e) < 0)
            return -1;
        if (strcmp(obuf, "survive") == 0) r->rules.objective = RECIPE_OBJ_SURVIVE;
        else if (strcmp(obuf, "score") == 0) r->rules.objective = RECIPE_OBJ_SCORE;
        else if (strcmp(obuf, "clear") == 0) r->rules.objective = RECIPE_OBJ_CLEAR;
        else { efail(e, "unknown objective: %s", obuf); return -1; }
        r->rules.has_duration = 0;
        r->rules.duration = 0.0f;
        r->rules.target_score = 0;
        if (obj_get(p, node, "duration_s") >= 0) {
            double v = 0;
            if (get_number(p, obj_get(p, node, "duration_s"),
                           "rules.duration_s", 5, 600, &v, e) < 0)
                return -1;
            r->rules.has_duration = 1;
            r->rules.duration = (float)v;
        }
        if (r->rules.objective == RECIPE_OBJ_SURVIVE
                && !r->rules.has_duration) {
            efail(e, "rules.duration_s is required for survive");
            return -1;
        }
        if (obj_get(p, node, "target_score") >= 0) {
            if (r->rules.objective != RECIPE_OBJ_SCORE) {
                efail(e, "rules.target_score is only allowed for score");
                return -1;
            }
            if (get_int(p, obj_get(p, node, "target_score"),
                        "rules.target_score", 1, 1000000,
                        &r->rules.target_score, e) < 0)
                return -1;
        } else if (r->rules.objective == RECIPE_OBJ_SCORE) {
            efail(e, "rules.target_score is required for score");
            return -1;
        }
    }

    /* audio (optional) */
    r->audio_shoot[0] = r->audio_hit[0] = r->audio_pickup[0] = '\0';
    node = obj_get(p, root, "audio");
    if (node >= 0) {
        char *dest[3] = {r->audio_shoot, r->audio_hit, r->audio_pickup};
        if (p->nodes[node].type != N_OBJECT) {
            efail(e, "audio must be an object");
            return -1;
        }
        if (check_keys(p, node, AUDIO_KEYS,
                       (int)(sizeof(AUDIO_KEYS) / sizeof(AUDIO_KEYS[0])),
                       e, "audio") < 0)
            return -1;
        for (i = 0; i < 3; i++) {
            int an = obj_get(p, node, AUDIO_KEYS[i]);
            if (an >= 0) {
                char field[32];
                snprintf(field, sizeof(field), "audio.%s", AUDIO_KEYS[i]);
                if (get_asset_path(p, an, field, ".wav", dest[i],
                                   RECIPE_NAME_MAX, e) < 0)
                    return -1;
            }
        }
    }
    return 0;
}

int recipe_load(const char *path, Recipe *out, char *err, size_t err_size)
{
    Parser *p = &g_parser;
    FILE *f;
    size_t n;
    Ectx e;

    if (err == NULL || err_size == 0) {
        err = g_parser.err;
        err_size = sizeof(g_parser.err);
    }
    err[0] = '\0';
    memset(p, 0, sizeof(*p));
    memset(&e, 0, sizeof(e));
    e.err = err;
    e.err_size = err_size;

    f = fopen(path, "rb");
    if (f == NULL) {
        snprintf(err, err_size, "cannot open recipe: %s", path);
        return -1;
    }
    n = fread(g_filebuf, 1, RECIPE_MAX_FILE + 1, f);
    fclose(f);
    if (n == 0) {
        snprintf(err, err_size, "recipe file is empty");
        return -1;
    }
    if (n > RECIPE_MAX_FILE) {
        snprintf(err, err_size, "recipe exceeds %d bytes", RECIPE_MAX_FILE);
        return -1;
    }
    g_filebuf[n] = '\0';
    p->src = g_filebuf;
    p->src_len = n;
    p->pos = 0;

    skip_ws(p);
    if (parse_value(p, 0, -1, 0) < 0) {
        snprintf(err, err_size, "recipe JSON error: %s", p->err);
        return -1;
    }
    skip_ws(p);
    if (p->pos != p->src_len) {
        snprintf(err, err_size, "recipe JSON error: trailing data");
        return -1;
    }
    memset(out, 0, sizeof(*out));
    if (parse_recipe(p, out, &e) < 0) {
        if (!e.failed)
            snprintf(err, err_size, "recipe validation failed");
        return -1;
    }
    return 0;
}
