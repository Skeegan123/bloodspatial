// Standalone adapter check. Run from this directory on a private X server.
// out=$(mktemp -d)
// cc linux_tests.c $(pkg-config --cflags --libs gtk+-3.0) -lm -o "$out/input"
// GDK_BACKEND=x11 xvfb-run -a "$out/input"
#include <assert.h>
#include "linux.c"

static void key(guint symbol, guint16 code, gboolean down, guint32 time) {
    GdkEvent e={0};
    e.key.type=down ? GDK_KEY_PRESS : GDK_KEY_RELEASE;
    e.key.keyval=symbol;
    e.key.hardware_keycode=code;
    e.key.time=time;
    event(window,&e,NULL);
}

static gboolean delayed_release(gpointer data) {
    key(GDK_KEY_w,25,FALSE,GPOINTER_TO_UINT(data));
    return G_SOURCE_REMOVE;
}

static void clocks(void) {
    const guint32 origins[]={1, 60000000, G_MAXUINT32-20};
    for (unsigned i=0;i<G_N_ELEMENTS(origins);i++) {
        Tap t={1000000,origins[i],origins[i]+40};
        assert(fresh_tap(t,1050000,0));
        assert(!fresh_tap(t,1300000,0));
        assert(fresh_tap(t,1050000,t.down+40));
        assert(!fresh_tap(t,1050000,t.down+700));
        t.up=t.down+300;
        assert(!fresh_tap(t,1050000,0));
    }
}

int main(void) {
    clocks();
    assert(bst_open(800,540,1));
    GdkWindow *w=gtk_widget_get_window(window);
    gdk_window_focus(w,GDK_CURRENT_TIME);
    gdk_display_sync(gtk_widget_get_display(window));
    double out[12];
    while (bst_next(out,12,0) || gtk_events_pending()) {}
    assert(gtk_window_has_toplevel_focus(GTK_WINDOW(window)));

    // A stalled renderer can delay both events before GTK dispatches
    // either. A 40 ms tap need not be a recent tap.
    last_drain=g_get_monotonic_time()-700*G_TIME_SPAN_MILLISECOND;
    gint64 before=last_drain;
    Input *ordinary=g_new0(Input,1);
    ordinary->kind=3;
    g_queue_push_tail(&events,ordinary);
    assert(bst_next(out,12,0)==3 && last_drain==before);
    key(GDK_KEY_w,25,TRUE,1000);
    key(GDK_KEY_w,25,FALSE,1040);
    assert(bst_next(out,12,0)==7);
    assert(!fresh_tap(pressed_at[0],g_get_monotonic_time(),0));
    assert(fresh_tap(pressed_at[0],g_get_monotonic_time(),1050));
    bst_discard_movement();

    // A queued keydown may have been released during a long redraw.
    guint32 past=server_time()-700;
    last_drain=g_get_monotonic_time()-700*G_TIME_SPAN_MILLISECOND;
    key(GDK_KEY_w,25,TRUE,past);
    g_idle_add(delayed_release,GUINT_TO_POINTER(past+40));
    assert(bst_next(out,12,0)==7 && !held && !bst_movement());

    // Dispatch one batch before Blood sees the click that opens a field.
    guint32 time=server_time();
    key(GDK_KEY_Shift_L,50,TRUE,time);
    GdkEvent click={0};
    click.button.type=GDK_BUTTON_PRESS;
    click.button.button=1;
    click.button.time=time;
    event(canvas,&click,NULL);
    key(GDK_KEY_W,25,TRUE,time);
    key(GDK_KEY_W,25,FALSE,time);
    key(GDK_KEY_Shift_L,50,FALSE,time);
    assert(bst_next(out,12,0)==7 && !(bst_movement()&63));
    assert(bst_next(out,12,0)==1);
    bst_discard_movement();
    assert(bst_next(out,12,0)==7 && out[8]=='w' && !bst_movement());

    // A queued press must not revive after the window regains focus.
    key(GDK_KEY_w,25,TRUE,time);
    GdkEvent loss={0};
    loss.focus_change.type=GDK_FOCUS_CHANGE;
    event(window,&loss,NULL);
    assert(bst_next(out,12,0)==7 && !bst_movement());

    time=server_time();
    key(GDK_KEY_w,25,TRUE,time);
    key(GDK_KEY_w,25,FALSE,time);
    assert(bst_next(out,12,0)==7 && bst_movement()==1);
    assert(!bst_movement());
    bst_close();
    return 0;
}
