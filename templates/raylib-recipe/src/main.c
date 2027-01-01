/*
 * raylib-recipe — data-driven PlayOS Raylib 6.0 recipe runtime template (Sprint 138).
 *
 * Loads data/recipe.json (game-recipe-v1) and interprets the fixed bounded
 * behavior set (static/patrol/drift/chase/shoot/bounce) for entity kinds
 * (enemy/hazard/collectible/brick/ball) on a virtual 1280x720 canvas.
 *
 * SPDX-License-Identifier: MIT
 */
#include <raylib.h>
#include <playos/playos.h>

#include "recipe.h"

#include <math.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define TAG            "recipe"
#define CANVAS_W       1280.0f
#define CANVAS_H       720.0f
#define MAX_LIVE       256
#define MAX_PROJ       128
#define PLAYER_MARGIN  18.0f
#define BEST_FILE      "recipe-best.txt"

typedef struct {
    int active;
    int def_idx;
    int kind;
    int behavior;
    float x, y;
    float vx, vy;
    float size;
    int hits;
    float fire_timer;
} LiveEntity;

typedef struct {
    int active;
    int enemy;
    float x, y;
    float vx, vy;
    float size;
} Projectile;

typedef struct {
    int spawned;
    int grid_done;
    float timer;
} SpawnState;

typedef struct {
    Recipe recipe;
    int running;
    int backgrounded;
    int controller_state;
    int audio_inited;
    int audio_ready;
    int lives;
    int score;
    int best;
    int status;          /* 0 playing, 1 won, 2 lost */
    float status_timer;
    float elapsed;
    float invuln;
    int level_index;
    float level_time;
    float player_x, player_y;
    float fire_timer;
    unsigned rng_state;
    int spawn_seq;
    SpawnState spawns[RECIPE_MAX_SPAWNS];
    LiveEntity live[MAX_LIVE];
    Projectile proj[MAX_PROJ];
    Texture2D player_tex;
    Texture2D tex[RECIPE_MAX_ENTITIES];
    Sound snd_shoot;
    Sound snd_hit;
    Sound snd_pickup;
    int has_shoot;
    int has_hit;
    int has_pickup;
    char saves_dir[512];
    char err[256];
} Game;

static Game g;
static volatile sig_atomic_t g_stop_requested = 0;

static void on_stop_signal(int sig)
{
    (void)sig;
    g_stop_requested = 1;
}

static unsigned rng_next(void)
{
    g.rng_state = 1664525u * g.rng_state + 1013904223u;
    return g.rng_state;
}

static Color col(RecipeColor c)
{
    Color out;
    out.r = c.r;
    out.g = c.g;
    out.b = c.b;
    out.a = 255;
    return out;
}

static Rectangle rect_at(float x, float y, float size)
{
    Rectangle r;
    r.x = x - size * 0.5f;
    r.y = y - size * 0.5f;
    r.width = size;
    r.height = size;
    return r;
}

static int overlap(Rectangle a, Rectangle b)
{
    return a.x < b.x + b.width && a.x + a.width > b.x
        && a.y < b.y + b.height && a.y + a.height > b.y;
}

static float clampf(float v, float lo, float hi)
{
    if (v < lo) return lo;
    if (v > hi) return hi;
    return v;
}

static void play_cue(int which)
{
    Sound *s = NULL;
    if (!g.audio_ready || g.backgrounded)
        return;
    if (which == 0 && g.has_shoot) s = &g.snd_shoot;
    else if (which == 1 && g.has_hit) s = &g.snd_hit;
    else if (which == 2 && g.has_pickup) s = &g.snd_pickup;
    if (s != NULL && s->frameCount > 0)
        PlaySound(*s);
}

static void load_best(void)
{
    char path[700];
    FILE *f;
    int v = 0;
    g.best = 0;
    if (g.saves_dir[0] == '\0')
        return;
    snprintf(path, sizeof(path), "%s/%s", g.saves_dir, BEST_FILE);
    f = fopen(path, "r");
    if (f == NULL)
        return;
    if (fscanf(f, "%d", &v) == 1 && v > 0)
        g.best = v;
    fclose(f);
}

static void save_best(void)
{
    char path[700];
    char text[32];
    int n;
    if (g.saves_dir[0] == '\0')
        return;
    snprintf(path, sizeof(path), "%s/%s", g.saves_dir, BEST_FILE);
    n = snprintf(text, sizeof(text), "%d\n", g.best);
    if (n > 0) {
        int rc = playos_storage_atomic_write(path, text, (size_t)n);
        PLAYOS_LOG_I(TAG, "best score saved: %d (rc=%d)", g.best, rc);
    }
}

static void clear_entities(void)
{
    int i;
    for (i = 0; i < MAX_LIVE; i++)
        g.live[i].active = 0;
    for (i = 0; i < MAX_PROJ; i++)
        g.proj[i].active = 0;
}

static int bricks_alive(void)
{
    int i, n = 0;
    for (i = 0; i < MAX_LIVE; i++) {
        if (g.live[i].active && g.live[i].kind == RECIPE_KIND_BRICK)
            n++;
    }
    return n;
}

static float level_window(void)
{
    if (g.recipe.rules.has_duration && g.recipe.level_count > 0)
        return g.recipe.rules.duration / (float)g.recipe.level_count;
    return 15.0f;
}

static void spawn_live(int def_idx, float x, float y)
{
    const RecipeEntityDef *d = &g.recipe.entities[def_idx];
    int i, slot = -1;
    float sign;
    for (i = 0; i < MAX_LIVE; i++) {
        if (!g.live[i].active) {
            slot = i;
            break;
        }
    }
    if (slot < 0)
        return;
    memset(&g.live[slot], 0, sizeof(LiveEntity));
    g.live[slot].active = 1;
    g.live[slot].def_idx = def_idx;
    g.live[slot].kind = d->kind;
    g.live[slot].behavior = d->behavior;
    g.live[slot].x = x;
    g.live[slot].y = y;
    g.live[slot].size = d->size;
    g.live[slot].hits = d->hits;
    g.spawn_seq++;
    sign = (g.spawn_seq & 1) ? -1.0f : 1.0f;
    switch (d->behavior) {
    case RECIPE_BEH_PATROL:
        g.live[slot].vx = sign * d->speed;
        break;
    case RECIPE_BEH_SHOOT:
        g.live[slot].vx = sign * d->speed;
        g.live[slot].fire_timer = 0.8f;
        break;
    case RECIPE_BEH_DRIFT:
        g.live[slot].vy = d->speed;
        break;
    case RECIPE_BEH_BOUNCE:
        g.live[slot].x = g.player_x;
        g.live[slot].y = g.player_y - 16.0f;
        g.live[slot].vx = sign * d->speed * 0.6f;
        g.live[slot].vy = -fabsf(d->speed) * 0.8f;
        break;
    default:
        break;
    }
}

static void spawn_pattern(const RecipeSpawn *sp, int seq, float *x, float *y)
{
    const RecipeEntityDef *d = &g.recipe.entities[sp->entity_idx];
    float margin = 80.0f;
    float size = d->size;
    *x = CANVAS_W * 0.5f;
    *y = 100.0f;
    switch (sp->pattern) {
    case RECIPE_PATTERN_TOP:
        *x = margin + (CANVAS_W - 2.0f * margin)
            * ((float)(seq + 1) / (float)(sp->count + 1));
        *y = (d->behavior == RECIPE_BEH_DRIFT) ? -size : (size * 0.5f + 60.0f);
        break;
    case RECIPE_PATTERN_SIDES:
        *x = (seq & 1) ? -size : CANVAS_W + size;
        *y = 80.0f + (CANVAS_H - 240.0f)
            * ((float)(seq + 1) / (float)(sp->count + 1));
        break;
    case RECIPE_PATTERN_RANDOM:
        *x = 80.0f + (float)(rng_next() % 1120u);
        *y = 90.0f + (float)(rng_next() % 420u);
        break;
    case RECIPE_PATTERN_GRID: {
        int col = seq % sp->cols;
        int row = seq / sp->cols;
        float cell_w = (CANVAS_W - 120.0f) / (float)sp->cols;
        *x = 60.0f + cell_w * ((float)col + 0.5f);
        *y = 76.0f + 44.0f * (float)row;
        break;
    }
    default:
        break;
    }
}

static void enter_level(int idx)
{
    int i;
    clear_entities();
    g.level_index = idx;
    g.level_time = 0.0f;
    g.fire_timer = 0.0f;
    memset(g.spawns, 0, sizeof(g.spawns));
    for (i = 0; i < MAX_LIVE; i++)
        g.live[i].active = 0;
    /* immediate grid spawns (delay 0) happen on the first update tick */
}

static void reset_game(void)
{
    int i;
    g.score = 0;
    g.lives = g.recipe.player.lives;
    g.elapsed = 0.0f;
    g.invuln = 0.0f;
    g.status = 0;
    g.status_timer = 0.0f;
    g.player_x = CANVAS_W * 0.5f;
    g.player_y = (g.recipe.player.movement == RECIPE_MOVE_HORIZONTAL)
        ? CANVAS_H - 52.0f : CANVAS_H * 0.5f;
    g.spawn_seq = 0;
    enter_level(0);
    for (i = 0; i < MAX_PROJ; i++)
        g.proj[i].active = 0;
}

static void win_game(void)
{
    if (g.status != 0)
        return;
    g.status = 1;
    g.status_timer = 2.5f;
    PLAYOS_LOG_I(TAG, "won: score=%d best=%d elapsed=%.1f",
                 g.score, g.best, (double)g.elapsed);
    if (g.score > g.best)
        g.best = g.score;
    save_best();
}

static void lose_game(void)
{
    if (g.status != 0)
        return;
    g.status = 2;
    g.status_timer = 2.5f;
    PLAYOS_LOG_I(TAG, "lost: score=%d lives=%d elapsed=%.1f",
                 g.score, g.lives, (double)g.elapsed);
    if (g.score > g.best)
        g.best = g.score;
    save_best();
}

static void lose_life(void)
{
    if (g.status != 0 || g.invuln > 0.0f)
        return;
    g.lives--;
    g.invuln = 1.0f;
    PLAYOS_LOG_I(TAG, "life lost: lives=%d", g.lives);
    play_cue(1);
    if (g.lives <= 0)
        lose_game();
}

static void add_score(int v)
{
    g.score += v;
    if (g.score > g.best)
        g.best = g.score;
    PLAYOS_LOG_I(TAG, "score=%d", g.score);
}

static void spawn_projectile(int enemy, float x, float y, float vx, float vy,
                             float size)
{
    int i;
    for (i = 0; i < MAX_PROJ; i++) {
        if (!g.proj[i].active) {
            g.proj[i].active = 1;
            g.proj[i].enemy = enemy;
            g.proj[i].x = x;
            g.proj[i].y = y;
            g.proj[i].vx = vx;
            g.proj[i].vy = vy;
            g.proj[i].size = size;
            return;
        }
    }
}

static int spawns_done(void)
{
    const RecipeLevel *lvl = &g.recipe.levels[g.level_index];
    int i;
    for (i = 0; i < lvl->spawn_count; i++) {
        const RecipeSpawn *sp = &lvl->spawns[i];
        const SpawnState *st = &g.spawns[i];
        if (sp->pattern == RECIPE_PATTERN_GRID) {
            if (!st->grid_done)
                return 0;
        } else if (st->spawned < sp->count) {
            return 0;
        }
    }
    return 1;
}

static void update_spawns(float dt)
{
    const RecipeLevel *lvl = &g.recipe.levels[g.level_index];
    int i;
    for (i = 0; i < lvl->spawn_count; i++) {
        const RecipeSpawn *sp = &lvl->spawns[i];
        SpawnState *st = &g.spawns[i];
        st->timer += dt;
        if (sp->pattern == RECIPE_PATTERN_GRID) {
            if (!st->grid_done && st->timer >= sp->delay) {
                int k;
                for (k = 0; k < sp->count; k++) {
                    float x = 0.0f, y = 0.0f;
                    spawn_pattern(sp, k, &x, &y);
                    spawn_live(sp->entity_idx, x, y);
                }
                st->spawned = sp->count;
                st->grid_done = 1;
            }
        } else {
            while (st->spawned < sp->count
                    && st->timer >= sp->delay + sp->interval * (float)st->spawned) {
                float x = 0.0f, y = 0.0f;
                spawn_pattern(sp, st->spawned, &x, &y);
                spawn_live(sp->entity_idx, x, y);
                st->spawned++;
            }
        }
    }
}

static void respawn_ball(void)
{
    int i;
    for (i = 0; i < g.recipe.entity_count; i++) {
        const RecipeEntityDef *d = &g.recipe.entities[i];
        if (d->kind == RECIPE_KIND_BALL && d->behavior == RECIPE_BEH_BOUNCE) {
            spawn_live(i, g.player_x, g.player_y - 16.0f);
            return;
        }
    }
}

static void update_input(float dt)
{
    PlayOSControllerState cs;
    float ax = 0.0f, ay = 0.0f;
    int fire = 0;
    int connected = playos_input_controller_connected();
    if (connected != g.controller_state) {
        g.controller_state = connected;
        PLAYOS_LOG_I(TAG, "controller %s", connected ? "connected" : "disconnected");
    }
    memset(&cs, 0, sizeof(cs));
    if (connected && playos_input_get_controller_state(&cs) == 0) {
        ax = cs.axes[PLAYOS_AXIS_LEFT_X];
        ay = cs.axes[PLAYOS_AXIS_LEFT_Y];
        if (playos_input_button_down(&cs, PLAYOS_BUTTON_DPAD_LEFT)) ax = -1.0f;
        if (playos_input_button_down(&cs, PLAYOS_BUTTON_DPAD_RIGHT)) ax = 1.0f;
        if (playos_input_button_down(&cs, PLAYOS_BUTTON_DPAD_UP)) ay = -1.0f;
        if (playos_input_button_down(&cs, PLAYOS_BUTTON_DPAD_DOWN)) ay = 1.0f;
        if (fabsf(ax) < 0.2f) ax = 0.0f;
        if (fabsf(ay) < 0.2f) ay = 0.0f;
        fire = playos_input_button_down(&cs, PLAYOS_BUTTON_SOUTH);
        if (playos_input_button_down(&cs, PLAYOS_BUTTON_EAST))
            g.running = 0;
    }
    if (g.recipe.player.movement == RECIPE_MOVE_HORIZONTAL) {
        g.player_x += ax * g.recipe.player.speed * dt;
        g.player_y = CANVAS_H - 52.0f;
    } else {
        g.player_x += ax * g.recipe.player.speed * dt;
        g.player_y += ay * g.recipe.player.speed * dt;
    }
    g.player_x = clampf(g.player_x, PLAYER_MARGIN + g.recipe.player.size * 0.5f,
                        CANVAS_W - PLAYER_MARGIN - g.recipe.player.size * 0.5f);
    g.player_y = clampf(g.player_y, PLAYER_MARGIN + g.recipe.player.size * 0.5f,
                        CANVAS_H - PLAYER_MARGIN - g.recipe.player.size * 0.5f);

    if (g.recipe.player.fire == RECIPE_FIRE_BULLET) {
        if (g.fire_timer > 0.0f)
            g.fire_timer -= dt;
        if (fire && g.fire_timer <= 0.0f) {
            spawn_projectile(0, g.player_x,
                             g.player_y - g.recipe.player.size * 0.5f - 6.0f,
                             0.0f, -540.0f, 8.0f);
            g.fire_timer = g.recipe.player.fire_interval;
            play_cue(0);
        }
    }
}

static void update_entities(float dt)
{
    Rectangle player_rect = rect_at(g.player_x, g.player_y,
                                    g.recipe.player.size);
    int i, j;
    for (i = 0; i < MAX_LIVE; i++) {
        LiveEntity *e = &g.live[i];
        const RecipeEntityDef *d;
        if (!e->active)
            continue;
        d = &g.recipe.entities[e->def_idx];
        switch (e->behavior) {
        case RECIPE_BEH_PATROL:
        case RECIPE_BEH_SHOOT:
            e->x += e->vx * dt;
            if (e->x < e->size * 0.5f) {
                e->x = e->size * 0.5f;
                e->vx = fabsf(e->vx);
            } else if (e->x > CANVAS_W - e->size * 0.5f) {
                e->x = CANVAS_W - e->size * 0.5f;
                e->vx = -fabsf(e->vx);
            }
            if (e->behavior == RECIPE_BEH_SHOOT) {
                e->fire_timer -= dt;
                if (e->fire_timer <= 0.0f) {
                    float dx = g.player_x - e->x;
                    float dy = g.player_y - e->y;
                    float len = sqrtf(dx * dx + dy * dy);
                    if (len < 1.0f) len = 1.0f;
                    spawn_projectile(1, e->x, e->y + e->size * 0.5f,
                                     dx / len * 190.0f, dy / len * 190.0f,
                                     10.0f);
                    e->fire_timer = 0.8f;
                }
            }
            break;
        case RECIPE_BEH_DRIFT:
            e->y += e->vy * dt;
            if (e->y > CANVAS_H + e->size)
                e->active = 0;
            break;
        case RECIPE_BEH_CHASE: {
            float dx = g.player_x - e->x;
            float dy = g.player_y - e->y;
            float len = sqrtf(dx * dx + dy * dy);
            if (len > 0.001f) {
                e->vx = dx / len * d->speed;
                e->vy = dy / len * d->speed;
                e->x += e->vx * dt;
                e->y += e->vy * dt;
            }
            break;
        }
        case RECIPE_BEH_BOUNCE:
            e->x += e->vx * dt;
            e->y += e->vy * dt;
            if (e->x < e->size * 0.5f) {
                e->x = e->size * 0.5f;
                e->vx = fabsf(e->vx);
            } else if (e->x > CANVAS_W - e->size * 0.5f) {
                e->x = CANVAS_W - e->size * 0.5f;
                e->vx = -fabsf(e->vx);
            }
            if (e->y < e->size * 0.5f) {
                e->y = e->size * 0.5f;
                e->vy = fabsf(e->vy);
            }
            if (e->y > CANVAS_H + e->size) {
                e->active = 0;
                lose_life();
                if (g.status == 0)
                    respawn_ball();
                continue;
            }
            break;
        default:
            break;
        }
        if (!e->active)
            continue;
        if (e->behavior == RECIPE_BEH_BOUNCE) {
            Rectangle er = rect_at(e->x, e->y, e->size);
            if (overlap(er, player_rect) && e->vy > 0.0f) {
                float half = (e->size + g.recipe.player.size) * 0.5f;
                float rel = clampf((e->x - g.player_x) / half, -0.8f, 0.8f);
                float spd = d->speed > 0.0f ? d->speed : 180.0f;
                e->vx = rel * spd;
                e->vy = -fabsf(spd * 0.8f);
                e->y = g.player_y - g.recipe.player.size * 0.5f
                    - e->size * 0.5f - 1.0f;
            }
            for (j = 0; j < MAX_LIVE; j++) {
                LiveEntity *b = &g.live[j];
                Rectangle br, rr;
                float dx, dy;
                if (j == i || !b->active
                        || b->kind != RECIPE_KIND_BRICK)
                    continue;
                br = rect_at(b->x, b->y, b->size);
                rr = rect_at(e->x, e->y, e->size);
                if (!overlap(rr, br))
                    continue;
                b->hits--;
                if (b->hits <= 0) {
                    b->active = 0;
                    add_score(g.recipe.entities[b->def_idx].score);
                    play_cue(2);
                }
                dx = e->x - b->x;
                dy = e->y - b->y;
                if (fabsf(dx) > fabsf(dy))
                    e->vx = -e->vx;
                else
                    e->vy = -e->vy;
                break;
            }
            continue;
        }
        {
            Rectangle er = rect_at(e->x, e->y, e->size);
            if (!overlap(er, player_rect))
                continue;
            if (e->kind == RECIPE_KIND_COLLECTIBLE) {
                e->active = 0;
                add_score(d->score);
                play_cue(2);
            } else if (e->kind == RECIPE_KIND_ENEMY
                    || e->kind == RECIPE_KIND_HAZARD) {
                e->active = 0;
                lose_life();
            }
        }
    }
}

static void update_projectiles(float dt)
{
    Rectangle player_rect = rect_at(g.player_x, g.player_y,
                                    g.recipe.player.size);
    int i, j;
    for (i = 0; i < MAX_PROJ; i++) {
        Projectile *p = &g.proj[i];
        if (!p->active)
            continue;
        p->x += p->vx * dt;
        p->y += p->vy * dt;
        if (p->x < 0.0f || p->x > CANVAS_W || p->y < 0.0f
                || p->y > CANVAS_H) {
            p->active = 0;
            continue;
        }
        if (p->enemy) {
            if (overlap(rect_at(p->x, p->y, p->size), player_rect)) {
                p->active = 0;
                lose_life();
            }
            continue;
        }
        for (j = 0; j < MAX_LIVE; j++) {
            LiveEntity *e = &g.live[j];
            if (!e->active)
                continue;
            if (e->kind != RECIPE_KIND_ENEMY && e->kind != RECIPE_KIND_BRICK)
                continue;
            if (!overlap(rect_at(p->x, p->y, p->size),
                         rect_at(e->x, e->y, e->size)))
                continue;
            p->active = 0;
            e->hits--;
            if (e->hits <= 0) {
                e->active = 0;
                add_score(g.recipe.entities[e->def_idx].score);
                play_cue(2);
            }
            break;
        }
    }
}

static void update_objective(float dt)
{
    const RecipeRules *r = &g.recipe.rules;
    if (g.status != 0) {
        g.status_timer -= dt;
        if (g.status_timer <= 0.0f)
            reset_game();
        return;
    }
    g.elapsed += dt;
    g.level_time += dt;
    if (g.invuln > 0.0f)
        g.invuln -= dt;

    if (r->objective == RECIPE_OBJ_SURVIVE) {
        if (g.elapsed >= r->duration) {
            win_game();
            return;
        }
    } else if (r->objective == RECIPE_OBJ_SCORE) {
        if (g.score >= r->target_score) {
            win_game();
            return;
        }
        if (r->has_duration && g.elapsed >= r->duration) {
            lose_game();
            return;
        }
    } else if (r->objective == RECIPE_OBJ_CLEAR) {
        if (r->has_duration && g.elapsed >= r->duration) {
            lose_game();
            return;
        }
        if (spawns_done() && bricks_alive() == 0) {
            if (g.level_index + 1 < g.recipe.level_count) {
                enter_level(g.level_index + 1);
            } else {
                win_game();
            }
            return;
        }
    }
    if (r->objective != RECIPE_OBJ_CLEAR
            && g.level_index + 1 < g.recipe.level_count
            && g.level_time >= level_window()) {
        enter_level(g.level_index + 1);
    }
}

static void game_update(float dt)
{
    update_input(dt);
    if (g.status == 0) {
        update_spawns(dt);
        update_entities(dt);
        update_projectiles(dt);
    }
    update_objective(dt);
}

/* ── rendering ───────────────────────────────────────────────────────────── */

static float view_scale(void)
{
    int w = GetScreenWidth();
    int h = GetScreenHeight();
    float sx = (w > 0) ? (float)w / CANVAS_W : 1.0f;
    float sy = (h > 0) ? (float)h / CANVAS_H : 1.0f;
    return sx < sy ? sx : sy;
}

static void draw_sprite(Texture2D tex, float x, float y, float size,
                        RecipeColor fallback, float scale, float ox, float oy)
{
    Rectangle dst;
    dst.x = ox + (x - size * 0.5f) * scale;
    dst.y = oy + (y - size * 0.5f) * scale;
    dst.width = size * scale;
    dst.height = size * scale;
    if (tex.id != 0) {
        Rectangle src = {0.0f, 0.0f, (float)tex.width, (float)tex.height};
        DrawTexturePro(tex, src, dst, (Vector2){0.0f, 0.0f}, 0.0f, WHITE);
    } else {
        DrawRectangleRec(dst, col(fallback));
    }
}

static RecipeColor fallback_color(int kind)
{
    switch (kind) {
    case RECIPE_KIND_ENEMY:
    case RECIPE_KIND_HAZARD:
        return g.recipe.danger;
    case RECIPE_KIND_COLLECTIBLE:
        return g.recipe.accent;
    case RECIPE_KIND_BRICK:
        return g.recipe.fg;
    case RECIPE_KIND_BALL:
        return g.recipe.fg;
    default:
        return g.recipe.accent;
    }
}

static void draw_game(void)
{
    int sw = GetScreenWidth();
    int sh = GetScreenHeight();
    float scale = view_scale();
    float ox = ((float)sw - CANVAS_W * scale) * 0.5f;
    float oy = ((float)sh - CANVAS_H * scale) * 0.5f;
    int i;
    int fsize = (int)(24.0f * scale);
    char line[160];
    Color bg = col(g.recipe.bg);
    Color fg = col(g.recipe.fg);
    Color accent = col(g.recipe.accent);
    Color danger = col(g.recipe.danger);

    if (fsize < 10) fsize = 10;
    ClearBackground(bg);
    DrawRectangleLinesEx((Rectangle){ox, oy, CANVAS_W * scale, CANVAS_H * scale},
                         (float)(2 * (scale > 1.0f ? scale : 1.0f)), accent);

    for (i = 0; i < MAX_LIVE; i++) {
        LiveEntity *e = &g.live[i];
        if (!e->active)
            continue;
        draw_sprite(g.tex[e->def_idx], e->x, e->y, e->size,
                    fallback_color(e->kind), scale, ox, oy);
    }
    draw_sprite(g.player_tex, g.player_x, g.player_y, g.recipe.player.size,
                g.recipe.accent, scale, ox, oy);
    for (i = 0; i < MAX_PROJ; i++) {
        Projectile *p = &g.proj[i];
        Rectangle r;
        if (!p->active)
            continue;
        r.x = ox + (p->x - p->size * 0.5f) * scale;
        r.y = oy + (p->y - p->size * 0.5f) * scale;
        r.width = p->size * scale;
        r.height = p->size * scale;
        DrawRectangleRec(r, p->enemy ? danger : accent);
    }

    snprintf(line, sizeof(line), "%s", g.recipe.title);
    DrawText(line, (int)(ox + 24.0f * scale), (int)(oy + 20.0f * scale),
             fsize, fg);
    snprintf(line, sizeof(line), "score %d  best %d  lives %d",
             g.score, g.best, g.lives);
    DrawText(line, (int)(ox + 24.0f * scale), (int)(oy + 52.0f * scale),
             fsize, accent);
    snprintf(line, sizeof(line), "level %d/%d  %s",
             g.level_index + 1, g.recipe.level_count, g.recipe.genre);
    DrawText(line, (int)(ox + 24.0f * scale),
             (int)(oy + 84.0f * scale), fsize, fg);

    if (g.status == 1) {
        DrawText("RECIPE COMPLETE", (int)(ox + 430.0f * scale),
                 (int)(oy + 330.0f * scale), fsize * 2, accent);
    } else if (g.status == 2) {
        DrawText("GAME OVER", (int)(ox + 470.0f * scale),
                 (int)(oy + 330.0f * scale), fsize * 2, danger);
    }
}

/* ── lifecycle/audio ─────────────────────────────────────────────────────── */

static void pause_audio(void)
{
    if (!g.audio_ready)
        return;
    if (g.has_shoot) StopSound(g.snd_shoot);
    if (g.has_hit) StopSound(g.snd_hit);
    if (g.has_pickup) StopSound(g.snd_pickup);
}

static void unload_all(void)
{
    int i;
    if (g.player_tex.id != 0)
        UnloadTexture(g.player_tex);
    for (i = 0; i < g.recipe.entity_count; i++) {
        if (g.tex[i].id != 0)
            UnloadTexture(g.tex[i]);
    }
    if (g.audio_ready) {
        if (g.has_shoot) UnloadSound(g.snd_shoot);
        if (g.has_hit) UnloadSound(g.snd_hit);
        if (g.has_pickup) UnloadSound(g.snd_pickup);
    }
    if (g.audio_inited)
        CloseAudioDevice();
}

int main(void)
{
    int i;
    double last;
    const char *saves;

    memset(&g, 0, sizeof(g));
    g.controller_state = -1;
    signal(SIGINT, on_stop_signal);
    signal(SIGTERM, on_stop_signal);

    if (recipe_load("data/recipe.json", &g.recipe, g.err, sizeof(g.err)) != 0) {
        PLAYOS_LOG_E(TAG, "invalid recipe: %s", g.err);
        fprintf(stderr, "[recipe] %s\n", g.err);
        return 1;
    }
    PLAYOS_LOG_I(TAG, "recipe %s (%s) entities=%d levels=%d",
                 g.recipe.id, g.recipe.genre, g.recipe.entity_count,
                 g.recipe.level_count);
    g.rng_state = 0x9E3779B9u;
    for (i = 0; g.recipe.id[i] != '\0'; i++)
        g.rng_state = (g.rng_state * 33u) ^ (unsigned char)g.recipe.id[i];

    saves = playos_storage_get_saves_path();
    if (saves != NULL && saves[0] != '\0') {
        snprintf(g.saves_dir, sizeof(g.saves_dir), "%s", saves);
    }
    load_best();

    InitWindow(1280, 720, "PlayOS Raylib Recipe");
    if (!IsWindowReady()) {
        PLAYOS_LOG_E(TAG, "InitWindow failed");
        return 1;
    }
    SetTargetFPS(60);

    g.player_tex = LoadTexture(g.recipe.player.sprite);
    for (i = 0; i < g.recipe.entity_count; i++)
        g.tex[i] = LoadTexture(g.recipe.entities[i].sprite);

    InitAudioDevice();
    g.audio_inited = 1;
    g.audio_ready = IsAudioDeviceReady() ? 1 : 0;
    if (g.audio_ready) {
        if (g.recipe.audio_shoot[0] != '\0') {
            g.snd_shoot = LoadSound(g.recipe.audio_shoot);
            g.has_shoot = g.snd_shoot.frameCount > 0;
        }
        if (g.recipe.audio_hit[0] != '\0') {
            g.snd_hit = LoadSound(g.recipe.audio_hit);
            g.has_hit = g.snd_hit.frameCount > 0;
        }
        if (g.recipe.audio_pickup[0] != '\0') {
            g.snd_pickup = LoadSound(g.recipe.audio_pickup);
            g.has_pickup = g.snd_pickup.frameCount > 0;
        }
    }

    reset_game();
    g.running = 1;
    last = GetTime();

    while (g.running && !g_stop_requested && !WindowShouldClose()) {
        PlayOSLifecycleEvent ev;
        double now = GetTime();
        float dt = (float)(now - last);
        last = now;
        if (dt < 0.0f) dt = 0.0f;
        if (dt > 0.05f) dt = 0.05f;

        while (playos_lifecycle_poll(&ev) == 1) {
            if (ev == PLAYOS_LIFECYCLE_BACKGROUND
                    || ev == PLAYOS_LIFECYCLE_SUSPEND) {
                g.backgrounded = 1;
                pause_audio();
            } else if (ev == PLAYOS_LIFECYCLE_RESUME
                    || ev == PLAYOS_LIFECYCLE_FOREGROUND) {
                g.backgrounded = 0;
            } else if (ev == PLAYOS_LIFECYCLE_TERMINATE) {
                g.running = 0;
            }
        }
        if (g.backgrounded) {
            WaitTime(0.05f);
            last = GetTime();
            continue;
        }
        game_update(dt);
        BeginDrawing();
        draw_game();
        EndDrawing();
    }

    if (g.score > g.best) {
        g.best = g.score;
    }
    save_best();
    unload_all();
    CloseWindow();
    return 0;
}
