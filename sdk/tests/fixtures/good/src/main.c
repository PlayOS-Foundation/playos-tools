/* SPDX-License-Identifier: MIT */
#include <raylib.h>
#include <playos/playos.h>

int main(void)
{
    PlayOSLifecycleEvent ev;
    int running = 1;
    InitWindow(320, 240, "PlayOS Acceptance Fixture");
    if (!IsWindowReady())
        return 1;
    SetTargetFPS(60);
    while (running && !WindowShouldClose()) {
        while (playos_lifecycle_poll(&ev) == 1) {
            if (ev == PLAYOS_LIFECYCLE_TERMINATE)
                running = 0;
        }
        BeginDrawing();
        ClearBackground(RAYWHITE);
        DrawText("acceptance fixture", 20, 20, 20, BLACK);
        EndDrawing();
    }
    CloseWindow();
    return 0;
}
