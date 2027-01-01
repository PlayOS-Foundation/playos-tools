/*
 * recipe.h — bounded game-recipe-v1 data model and loader (Sprint 138).
 *
 * SPDX-License-Identifier: MIT
 */
#ifndef PLAYOS_RECIPE_H
#define PLAYOS_RECIPE_H

#include <stddef.h>

#define RECIPE_MAX_FILE      65536
#define RECIPE_MAX_ENTITIES  32
#define RECIPE_MAX_LEVELS    8
#define RECIPE_MAX_SPAWNS    32
#define RECIPE_NAME_MAX      256
#define RECIPE_ID_MAX        33

enum { RECIPE_MOVE_FREE = 0, RECIPE_MOVE_HORIZONTAL = 1 };
enum { RECIPE_FIRE_NONE = 0, RECIPE_FIRE_BULLET = 1 };

enum {
    RECIPE_KIND_ENEMY = 0,
    RECIPE_KIND_HAZARD,
    RECIPE_KIND_COLLECTIBLE,
    RECIPE_KIND_BRICK,
    RECIPE_KIND_BALL
};

enum {
    RECIPE_BEH_STATIC = 0,
    RECIPE_BEH_PATROL,
    RECIPE_BEH_DRIFT,
    RECIPE_BEH_CHASE,
    RECIPE_BEH_SHOOT,
    RECIPE_BEH_BOUNCE
};

enum {
    RECIPE_PATTERN_TOP = 0,
    RECIPE_PATTERN_SIDES,
    RECIPE_PATTERN_RANDOM,
    RECIPE_PATTERN_GRID
};

enum {
    RECIPE_OBJ_SURVIVE = 0,
    RECIPE_OBJ_SCORE,
    RECIPE_OBJ_CLEAR
};

typedef struct {
    unsigned char r;
    unsigned char g;
    unsigned char b;
} RecipeColor;

typedef struct {
    char sprite[RECIPE_NAME_MAX];
    int movement;
    float speed;
    int lives;
    int fire;
    float fire_interval;
    float size;
} RecipePlayer;

typedef struct {
    char id[RECIPE_ID_MAX];
    int kind;
    int behavior;
    char sprite[RECIPE_NAME_MAX];
    float size;
    float speed;
    int hits;
    int score;
} RecipeEntityDef;

typedef struct {
    int entity_idx;
    int pattern;
    int count;
    float interval;
    float delay;
    int cols;
    int rows;
} RecipeSpawn;

typedef struct {
    char id[RECIPE_ID_MAX];
    int spawn_count;
    RecipeSpawn spawns[RECIPE_MAX_SPAWNS];
} RecipeLevel;

typedef struct {
    int objective;
    int has_duration;
    float duration;
    int target_score;
} RecipeRules;

typedef struct {
    char id[RECIPE_ID_MAX];
    char title[81];
    char genre[25];
    char version[17];
    RecipeColor bg;
    RecipeColor fg;
    RecipeColor accent;
    RecipeColor danger;
    RecipePlayer player;
    int entity_count;
    RecipeEntityDef entities[RECIPE_MAX_ENTITIES];
    int level_count;
    RecipeLevel levels[RECIPE_MAX_LEVELS];
    RecipeRules rules;
    char audio_shoot[RECIPE_NAME_MAX];
    char audio_hit[RECIPE_NAME_MAX];
    char audio_pickup[RECIPE_NAME_MAX];
} Recipe;

/* Load and strictly validate a game-recipe-v1 JSON file.
 * Returns 0 on success, -1 on error (err holds a bounded message). */
int recipe_load(const char *path, Recipe *out, char *err, size_t err_size);

#endif
