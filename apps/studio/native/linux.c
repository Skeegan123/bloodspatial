// GTK owns the window, event dispatch and native file dialogs. The same
// Cairo surface backs interactive rendering and offline smoke captures.
#include <gtk/gtk.h>
#ifdef GDK_WINDOWING_X11
#include <gdk/gdkx.h>
#endif
#include <limits.h>
#include <math.h>
#include <stdint.h>
#include <string.h>
#include <sys/resource.h>

typedef struct { gint64 earliest; guint32 down,up; } Tap;
typedef struct {
    uint32_t kind;
    double value[9];
    unsigned movement; // One-based index, zero for ordinary input.
    guint generation;
    Tap tap;
} Input;
static GtkWidget *window, *canvas;
static cairo_surface_t *image;
static cairo_t *pen;
static double scale, pinch;
static struct { guint32 time; guint button; double x,y; } previous;
static GQueue events = G_QUEUE_INIT;
static const guint movement_keys[] = {GDK_KEY_w,GDK_KEY_a,GDK_KEY_s,GDK_KEY_d,GDK_KEY_q,GDK_KEY_e,
                                     GDK_KEY_Shift_L,GDK_KEY_Shift_R};
static const guint shortcuts = GDK_CONTROL_MASK|GDK_MOD1_MASK|GDK_META_MASK|GDK_SUPER_MASK|
                               GDK_MOD4_MASK|GDK_MOD5_MASK;
static guint16 movement_codes[G_N_ELEMENTS(movement_keys)];
// Borrowed from events until key release, discard or dequeue, whichever comes first.
static Input *queued[G_N_ELEMENTS(movement_keys)];
static guint generation;
static uint32_t held, pressed;
static Tap pressed_at[6];
static gint64 last_drain;
static gboolean drained;

// GTK owns the accessibility nodes. An overlay keeps their allocation in
// logical window units without sizing the canvas or intercepting its gestures.
static GtkWidget *layer;
static GPtrArray *controls;
static guint used;
static GtkWidget *invoked;

static void activate_control(GtkWidget *button, gpointer user) {
    if (window && !invoked && gtk_widget_is_sensitive(window) && !gtk_grab_get_current())
        invoked=button;
}

static void remove_control(guint i) {
    GtkWidget *widget=g_ptr_array_index(controls,i);
    if (invoked==widget) invoked=NULL;
    gtk_widget_destroy(widget);
    g_ptr_array_remove_index(controls,i);
}

void bst_control(const uint8_t *key, size_t k, const uint8_t *name, size_t n,
                 double x, double y, double w, double h, uint32_t flags) {
    if (!layer || !k || !n) return;
    gboolean text=(flags&4)!=0;
    GtkWidget *widget=used<controls->len ? g_ptr_array_index(controls,used) : NULL;
    gchar *id=g_strndup((const char *)key,k);
    if (widget && (GTK_IS_LABEL(widget)!=text ||
                   g_strcmp0(g_object_get_data(G_OBJECT(widget),"key"),id))) {
        remove_control(used);
        widget=NULL;
    }
    if (!widget) {
        widget=text ? gtk_label_new(NULL) : gtk_button_new();
        g_object_set_data_full(G_OBJECT(widget),"key",id,g_free);
        gtk_widget_set_can_focus(widget,FALSE);
        if (!text) g_signal_connect(widget,"clicked",G_CALLBACK(activate_control),NULL);
        gtk_fixed_put(GTK_FIXED(layer),widget,(int)x,(int)y);
        gtk_widget_show(widget);
        g_ptr_array_insert(controls,used,widget);
    } else g_free(id);
    ++used;
    GtkAllocation *prev=g_object_get_data(G_OBJECT(widget),"bounds");
    GtkAllocation bounds={(int)x,(int)y,MAX(1,(int)w),MAX(1,(int)h)};
    if (!prev || memcmp(prev,&bounds,sizeof(bounds))) {
        if (!prev) {
            prev=g_new(GtkAllocation,1);
            g_object_set_data_full(G_OBJECT(widget),"bounds",prev,g_free);
        }
        *prev=bounds;
        gtk_fixed_move(GTK_FIXED(layer),widget,bounds.x,bounds.y);
        gtk_widget_set_size_request(widget,bounds.width,bounds.height);
    }
    gchar *title=g_strndup((const char *)name,n);
    AtkObject *item=gtk_widget_get_accessible(widget);
    if (g_strcmp0(atk_object_get_name(item),title)) {
        if (invoked==widget) invoked=NULL;
        atk_object_set_name(item,title);
        if (text) gtk_label_set_text(GTK_LABEL(widget),title);
    }
    g_free(title);
    guint old=GPOINTER_TO_UINT(g_object_get_data(G_OBJECT(widget),"flags"));
    if ((old^flags)&2) atk_object_notify_state_change(item,ATK_STATE_FOCUSED,(flags&2)!=0);
    if ((old^flags)&1) atk_object_notify_state_change(item,ATK_STATE_SELECTED,(flags&1)!=0);
    g_object_set_data(G_OBJECT(widget),"flags",GUINT_TO_POINTER(flags));
}

uint32_t bst_system_icons(void) { return 0; }

uint32_t bst_share(const uint8_t *bytes, size_t n, uint32_t reveal) {
    if (!window || !n || n>INT_MAX) return 0;
    if (!reveal) {
        GtkClipboard *clipboard=gtk_clipboard_get(GDK_SELECTION_CLIPBOARD);
        gtk_clipboard_set_text(clipboard,(const gchar *)bytes,(gint)n);
        gtk_clipboard_store(clipboard);
        return 1;
    }
    gchar *path=g_strndup((const gchar *)bytes,n);
    gchar *dir=g_file_test(path,G_FILE_TEST_IS_DIR) ? g_strdup(path) : g_path_get_dirname(path);
    gchar *uri=g_filename_to_uri(dir,NULL,NULL);
    gboolean shown=uri && gtk_show_uri_on_window(GTK_WINDOW(window),uri,GDK_CURRENT_TIME,NULL);
    g_free(uri);
    g_free(dir);
    g_free(path);
    return shown;
}

void bst_title(const uint8_t *text, size_t n) {
    if (!window) return;
    gchar *label = n ? g_strdup_printf("%.*s — BloodSpatial Studio", (int)n, (const char *)text) : NULL;
    gtk_window_set_title(GTK_WINDOW(window), label ? label : "BloodSpatial Studio");
    g_free(label);
}

uint64_t bst_rename(const uint8_t *name, size_t len, uint8_t *out, size_t n) {
    if (!window) return 0;
    held = pressed = 0;
    GtkWidget *d = gtk_dialog_new_with_buttons("Project name", GTK_WINDOW(window), GTK_DIALOG_MODAL,
                                             "_Cancel", GTK_RESPONSE_CANCEL, "_Save", GTK_RESPONSE_OK, NULL);
    GtkWidget *entry = gtk_entry_new();
    gtk_entry_set_width_chars(GTK_ENTRY(entry), 38);
    gchar *initial = g_strndup((const gchar *)name, len);
    gtk_entry_set_text(GTK_ENTRY(entry), initial);
    g_free(initial);
    gtk_entry_set_activates_default(GTK_ENTRY(entry), TRUE);
    gtk_dialog_set_default_response(GTK_DIALOG(d), GTK_RESPONSE_OK);
    gtk_container_add(GTK_CONTAINER(gtk_dialog_get_content_area(GTK_DIALOG(d))), entry);
    gtk_widget_show_all(d);
    uint64_t count = 0;
    if (gtk_dialog_run(GTK_DIALOG(d)) == GTK_RESPONSE_OK) {
        const gchar *s = gtk_entry_get_text(GTK_ENTRY(entry));
        count = strlen(s);
        if (!count) count = UINT64_MAX;
        if (count <= n) memcpy(out,s,count);
    }
    gtk_widget_destroy(d);
    return count;
}

// Retain hardware codes until release so repeat events cannot restart a walk.
void bst_discard_movement(void) {
    held=pressed=0;
    ++generation;
    memset(queued,0,sizeof(queued));
}

static void clear_keys(void) {
    bst_discard_movement();
    memset(movement_codes,0,sizeof(movement_codes));
}

static guint32 server_time(void) {
#ifdef GDK_WINDOWING_X11
    // The X server can run on another machine with a different time origin.
    GdkWindow *w=gtk_widget_get_window(window);
    if (GDK_IS_X11_WINDOW(w)) return gdk_x11_get_server_time(w);
#endif
    return GDK_CURRENT_TIME;
}

// Wayland timestamps have an unspecified origin. Compare only intervals
// within each clock. X11 also supplies the current time on the event clock.
static gboolean fresh_tap(Tap tap, gint64 now, guint32 server) {
    if (tap.down && tap.up && tap.up-tap.down>250) return FALSE;
    if (server && tap.down) return server-tap.down<=250;
    // A short press and release may have waited together through a long
    // render. Without a server clock, bound their age by the previous poll.
    return now-tap.earliest<=250*G_TIME_SPAN_MILLISECOND;
}

uint32_t bst_movement(void) {
    if (!window || !gtk_window_has_toplevel_focus(GTK_WINDOW(window))) {
        clear_keys();
        return 0;
    }
    if (!(held|pressed) || !drained || gdk_events_pending()) return 0;
    GdkKeymap *map=gdk_keymap_get_for_display(gtk_widget_get_display(window));
    guint state=gdk_keymap_get_modifier_state(map);
    if (state&shortcuts) { bst_discard_movement(); return 0; }
    // A press and release may both run in one GTK dispatch batch. Count
    // the press once, but do not replay old taps after a stall.
    uint32_t taps=pressed&~held;
    pressed=0;
    if (taps) {
        guint32 server=server_time();
        gint64 now=g_get_monotonic_time();
        for (unsigned i=0;i<G_N_ELEMENTS(pressed_at);i++)
            if ((taps&(1u<<i)) && !fresh_tap(pressed_at[i],now,server)) taps&=~(1u<<i);
    }
    // Either Shift key enables sprint.
    return taps | (held&63) | ((held&192) || (state&GDK_SHIFT_MASK) ? 64 : 0);
}

// Match the physical navigation keys used by the shared host interface.
// Text shortcuts use the separate, layout-aware character field.
static unsigned key_code(guint key) {
    switch (key) {
        case GDK_KEY_Escape: return 53;
        case GDK_KEY_Return: case GDK_KEY_KP_Enter: return 36;
        case GDK_KEY_Tab: case GDK_KEY_ISO_Left_Tab: return 48;
        case GDK_KEY_End: return 119;
        case GDK_KEY_Home: return 115;
        case GDK_KEY_Delete: return 117;
        case GDK_KEY_BackSpace: return 51;
        case GDK_KEY_Left: return 123;
        case GDK_KEY_Right: return 124;
        case GDK_KEY_Down: return 125;
        case GDK_KEY_Up: return 126;
        default: return 0;
    }
}

static gboolean event(GtkWidget *widget, GdkEvent *e, gpointer user) {
    Input input = {0};
    double *v = input.value;
    GdkModifierType state = 0;
    gdk_event_get_state(e,&state);
    gdk_event_get_coords(e,v,v+1);
    v[4] = !!(state&GDK_SHIFT_MASK) + 2*!!(state&GDK_META_MASK) +
           4*!!(state&GDK_CONTROL_MASK) + 8*!!(state&GDK_MOD1_MASK);
    switch (e->type) {
        case GDK_FOCUS_CHANGE:
            if (!e->focus_change.in) clear_keys();
            return FALSE;
        case GDK_DELETE: clear_keys(); input.kind=9; break;
        case GDK_BUTTON_PRESS: case GDK_BUTTON_RELEASE:
            input.kind=e->type==GDK_BUTTON_RELEASE ? 2 : 1;
            v[5]=e->button.button==3 ? 1 : e->button.button==1 ? 0 : 2;
            // GTK emits a second ordinary press before GDK_2BUTTON_PRESS.
            // Emit one action per press, including for toolbar buttons.
            if (e->type==GDK_BUTTON_PRESS) {
                int ms,dist;
                g_object_get(gtk_settings_get_default(),"gtk-double-click-time",&ms,
                             "gtk-double-click-distance",&dist,NULL);
                gboolean twice=previous.button==e->button.button && e->button.time-previous.time<=(guint)ms &&
                    fabs(previous.x-v[0])<=dist && fabs(previous.y-v[1])<=dist;
                v[6]=twice ? 2 : 1;
                previous.time=e->button.time;
                previous.button=twice ? 0 : e->button.button;
                previous.x=v[0]; previous.y=v[1];
            }
            break;
        case GDK_MOTION_NOTIFY:
            input.kind=(state&(GDK_BUTTON1_MASK|GDK_BUTTON2_MASK|GDK_BUTTON3_MASK)) ? 3 : 4;
            break;
        case GDK_TOUCHPAD_PINCH: {
            // GDK reports scale since BEGIN. The shared handler expects
            // log increments so a gesture can be applied one event at a time.
            const GdkEventTouchpadPinch *p=&e->touchpad_pinch;
            if (p->phase==GDK_TOUCHPAD_GESTURE_PHASE_BEGIN) pinch=1;
            else if (p->phase!=GDK_TOUCHPAD_GESTURE_PHASE_UPDATE) pinch=0;
            if (!pinch || !isfinite(p->scale) || p->scale<=0 || p->scale==pinch) return TRUE;
            input.kind=6;
            v[0]=p->x; v[1]=p->y; v[3]=log(p->scale/pinch);
            pinch=p->scale;
            break;
        }
        case GDK_SCROLL:
            input.kind=5;
            if (gdk_event_get_scroll_deltas(e,v+2,v+3)) { v[2]*=-40; v[3]*=-40; }
            else switch (e->scroll.direction) {
                case GDK_SCROLL_LEFT: v[2]=40; break;
                case GDK_SCROLL_RIGHT: v[2]=-40; break;
                case GDK_SCROLL_UP: v[3]=40; break;
                case GDK_SCROLL_DOWN: v[3]=-40; break;
                default: return FALSE;
            }
            if (v[2]==0 && v[3]==0) return TRUE;
            if ((state&GDK_CONTROL_MASK) && v[3]!=0) {
                input.kind=6;
                v[3]*=0.003;
            }
            break;
        case GDK_KEY_RELEASE:
            if (state&shortcuts) bst_discard_movement();
            for (unsigned i=0;i<G_N_ELEMENTS(movement_keys);i++) {
                if (movement_codes[i]!=e->key.hardware_keycode) continue;
                if (queued[i]) queued[i]->tap.up=e->key.time;
                else if (i<G_N_ELEMENTS(pressed_at)) pressed_at[i].up=e->key.time;
                queued[i]=NULL;
                movement_codes[i]=0;
                held&=~(1u<<i);
            }
            return FALSE;
        case GDK_KEY_PRESS: {
            guint key=gdk_keyval_to_lower(e->key.keyval);
            if (state&shortcuts) bst_discard_movement();
            for (unsigned i=0;i<G_N_ELEMENTS(movement_keys);i++) {
                if (movement_keys[i]!=key || movement_codes[i]) continue;
                if (!gtk_window_has_toplevel_focus(GTK_WINDOW(window))) break;
                // Remember shortcuts too, so auto-repeat cannot start a walk.
                movement_codes[i]=e->key.hardware_keycode;
                if (state&shortcuts) break;
                input.movement=i+1;
                input.generation=generation;
                input.tap.down=e->key.time;
                input.tap.earliest=last_drain;
                break;
            }
            input.kind=7;
            v[7]=key_code(e->key.keyval);
            v[8]=gdk_keyval_to_unicode(key);
            break;
        }
        default: return FALSE;
    }
    Input *next=g_new(Input,1);
    *next=input;
    if (next->movement) queued[next->movement-1]=next;
    g_queue_push_tail(&events,next);
    return TRUE;
}

static gboolean present(GtkWidget *widget, cairo_t *context, gpointer user) {
    if (!image) return FALSE;
    cairo_save(context);
    cairo_scale(context,1/scale,1/scale);
    cairo_set_source_surface(context,image,0,0);
    cairo_paint(context);
    cairo_restore(context);
    return TRUE;
}

int32_t bst_open(double w, double h, uint32_t mode) {
    previous.button=0;
    pinch=0;
    if (!mode) return 1;
    if (!gtk_init_check(NULL,NULL)) return 0;
    window=gtk_window_new(GTK_WINDOW_TOPLEVEL);
    // Required by gdk_x11_get_server_time for the property notification.
    gtk_widget_add_events(window,GDK_PROPERTY_CHANGE_MASK);
    gtk_window_set_title(GTK_WINDOW(window),"BloodSpatial Studio");
    gtk_window_set_default_size(GTK_WINDOW(window),(int)w,(int)h);
    canvas=gtk_drawing_area_new();
    gtk_widget_set_size_request(canvas,800,540);
    gtk_widget_add_events(canvas,GDK_POINTER_MOTION_MASK|GDK_BUTTON_PRESS_MASK|GDK_BUTTON_RELEASE_MASK|
                                 GDK_SCROLL_MASK|GDK_SMOOTH_SCROLL_MASK|GDK_TOUCHPAD_GESTURE_MASK);
    GtkWidget *overlay=gtk_overlay_new();
    layer=gtk_fixed_new();
    controls=g_ptr_array_new();
    gtk_widget_set_opacity(layer,0.0);
    gtk_container_add(GTK_CONTAINER(overlay),canvas);
    gtk_overlay_add_overlay(GTK_OVERLAY(overlay),layer);
    gtk_overlay_set_overlay_pass_through(GTK_OVERLAY(overlay),layer,TRUE);
    gtk_container_add(GTK_CONTAINER(window),overlay);
    g_signal_connect(window,"delete-event",G_CALLBACK(event),NULL);
    g_signal_connect(window,"key-press-event",G_CALLBACK(event),NULL);
    g_signal_connect(window,"key-release-event",G_CALLBACK(event),NULL);
    g_signal_connect(window,"focus-out-event",G_CALLBACK(event),NULL);
    g_signal_connect(canvas,"event",G_CALLBACK(event),NULL);
    g_signal_connect(canvas,"draw",G_CALLBACK(present),NULL);
    last_drain=g_get_monotonic_time();
    gtk_widget_show_all(window);
    return 1;
}

void bst_close(void) {
    clear_keys();
    if (window) gtk_widget_destroy(window);
    window=canvas=invoked=layer=NULL;
    if (controls) g_ptr_array_free(controls,TRUE);
    controls=NULL;
    g_queue_clear_full(&events,g_free);
    if (pen) cairo_destroy(pen);
    if (image) cairo_surface_destroy(image);
    pen=NULL;
    image=NULL;
}

uint64_t bst_peak(void) {
    struct rusage r;
    return getrusage(RUSAGE_SELF,&r) ? 0 : (uint64_t)r.ru_maxrss*1024;
}

static gboolean expire(gpointer active) {
    *(gboolean *)active=FALSE;
    return G_SOURCE_REMOVE;
}

void bst_dimensions(double *out, size_t n) {
    if (!canvas || !out || n<12) return;
    out[9]=gtk_widget_get_allocated_width(canvas);
    out[10]=gtk_widget_get_allocated_height(canvas);
    out[11]=gtk_widget_get_scale_factor(canvas);
}

uint32_t bst_next(double *out, size_t n, uint32_t wait) {
    if (!window || !out || n<12) return 9;
    // Pointer events can wake each timed wait. Poll once before blocking
    // so a stream of those events does not age the next tap artificially.
    gint64 poll_start=g_get_monotonic_time();
    // An idle still waits for any GTK dispatch. Resizing the canvas
    // changes bst_dimensions without queuing a pointer or keyboard event.
    gboolean idle=wait==UINT32_MAX && !invoked;
    if (g_queue_is_empty(&events) && !g_main_context_iteration(NULL,idle))
        last_drain=poll_start;
    if (wait && !idle && !invoked && g_queue_is_empty(&events)) {
        gboolean active=TRUE;
        guint timer=g_timeout_add(wait,expire,&active);
        while (active && !invoked && g_queue_is_empty(&events)) g_main_context_iteration(NULL,TRUE);
        if (active) g_source_remove(timer);
    }
    gint64 start=g_get_monotonic_time();
    // A release can still be unread on the display socket when its press
    // reaches the front of the application queue. Suspend movement if the
    // native queue cannot be drained within this iteration's budget.
    drained=FALSE;
    for (int i=0;i<32;i++) {
        const Input *front=g_queue_peek_head(&events);
        if (front && !front->movement && !(held|pressed)) break;
        if (!g_main_context_iteration(NULL,FALSE)) {
            last_drain=start;
            drained=TRUE;
            break;
        }
    }
    bst_dimensions(out,n);
    if (invoked && g_queue_is_empty(&events)) {
        GtkAllocation *b=g_object_get_data(G_OBJECT(invoked),"bounds");
        invoked=NULL;
        if (b) {
            memset(out,0,9*sizeof(*out));
            out[0]=b->x+0.5*b->width; out[1]=b->y+0.5*b->height;
            out[6]=1;
            return 1;
        }
    }
    Input *next=g_queue_pop_head(&events);
    if (!next) return 0;
    // GTK can dispatch a field click and a key in the same batch. Only
    // expose the press when Blood reaches that key, after earlier clicks.
    if (next->movement && next->generation==generation) {
        unsigned i=next->movement-1;
        if (queued[i]==next) {
            queued[i]=NULL;
            held|=1u<<i;
        }
        if (i<G_N_ELEMENTS(pressed_at)) {
            pressed_at[i]=next->tap;
            pressed|=1u<<i;
        }
    }
    uint32_t kind=next->kind;
    memcpy(out,next->value,sizeof(next->value));
    g_free(next);
    return kind;
}

int32_t bst_begin(uint32_t w, uint32_t h, double ratio) {
    if (!w || !h || w>32767 || h>32767 || !isfinite(ratio) || ratio<=0 || pen) return 0;
    if (image && (cairo_image_surface_get_width(image)!=(int)w || cairo_image_surface_get_height(image)!=(int)h)) {
        cairo_surface_destroy(image);
        image=NULL;
    }
    if (!image) image=cairo_image_surface_create(CAIRO_FORMAT_ARGB32,w,h);
    if (cairo_surface_status(image)!=CAIRO_STATUS_SUCCESS) return 0;
    scale=ratio;
    used=0;
    pen=cairo_create(image);
    cairo_scale(pen,ratio,ratio);
    cairo_set_line_cap(pen,CAIRO_LINE_CAP_ROUND);
    return cairo_status(pen)==CAIRO_STATUS_SUCCESS;
}

void bst_end(void) {
    while (controls && controls->len>used) remove_control(controls->len-1);
    cairo_destroy(pen);
    pen=NULL;
    if (canvas) gtk_widget_queue_draw(canvas);
}

void bst_capture(uint8_t *out, size_t n) {
    if (!image || !out) return;
    int w=cairo_image_surface_get_width(image),h=cairo_image_surface_get_height(image);
    if (n!=(size_t)w*h*4) return;
    cairo_surface_flush(image);
    const unsigned char *data=cairo_image_surface_get_data(image);
    int stride=cairo_image_surface_get_stride(image);
    for (int y=0;y<h;y++) {
        const uint32_t *p=(const uint32_t *)(data+(size_t)y*stride);
        for (int x=0;x<w;x++) {
            uint32_t c=p[x];
            *out++=c>>16; *out++=c>>8; *out++=c; *out++=c>>24;
        }
    }
}

static void color(uint32_t c) {
    cairo_set_source_rgba(pen,((c>>16)&255)/255.,((c>>8)&255)/255.,(c&255)/255.,(c>>24)/255.);
}

void bst_shape(uint32_t op, double x, double y, double w, double h, double r, uint32_t c) {
    if (op==3) { cairo_save(pen); cairo_rectangle(pen,x,y,w,h); cairo_clip(pen); return; }
    if (op==4) { cairo_restore(pen); return; }
    color(c);
    if (op==2) {
        cairo_set_line_width(pen,r);
        cairo_move_to(pen,x,y); cairo_line_to(pen,w,h); cairo_stroke(pen);
        return;
    }
    if (w<=0 || h<=0) return;
    if (op==1) {
        cairo_save(pen);
        cairo_translate(pen,x+w/2,y+h/2);
        cairo_scale(pen,w/2,h/2);
        cairo_arc(pen,0,0,1,0,2*G_PI);
        cairo_restore(pen);
    } else if (r>0) {
        r=MIN(r,MIN(w,h)/2);
        cairo_arc(pen,x+w-r,y+r,r,-G_PI_2,0);
        cairo_arc(pen,x+w-r,y+h-r,r,0,G_PI_2);
        cairo_arc(pen,x+r,y+h-r,r,G_PI_2,G_PI);
        cairo_arc(pen,x+r,y+r,r,G_PI,G_PI+G_PI_2);
        cairo_close_path(pen);
    } else cairo_rectangle(pen,x,y,w,h);
    cairo_fill(pen);
}

void bst_text(const uint8_t *p, size_t n, double x, double y, double w, double px, uint32_t style, uint32_t c) {
    if (w<=0 || !n || n>INT_MAX || !p || !g_utf8_validate((const char *)p,n,NULL)) return;
    PangoLayout *line=pango_cairo_create_layout(pen);
    PangoFontDescription *font=pango_font_description_new();
    pango_font_description_set_family(font,(style&32)?"Monospace":"Sans");
    pango_font_description_set_weight(font,(style&2)?PANGO_WEIGHT_SEMIBOLD:(style&1)?PANGO_WEIGHT_MEDIUM:PANGO_WEIGHT_NORMAL);
    pango_font_description_set_absolute_size(font,px*PANGO_SCALE);
    pango_layout_set_font_description(line,font);
    pango_font_description_free(font);
    pango_layout_set_text(line,(const char *)p,n);
    pango_layout_set_width(line,(int)(MIN(w,1000000.)*PANGO_SCALE));
    pango_layout_set_single_paragraph_mode(line,TRUE);
    pango_layout_set_ellipsize(line,PANGO_ELLIPSIZE_END);
    pango_layout_set_alignment(line,(style&4)?PANGO_ALIGN_CENTER:(style&8)?PANGO_ALIGN_RIGHT:PANGO_ALIGN_LEFT);
    int height;
    pango_layout_get_pixel_size(line,NULL,&height);
    color(c);
    cairo_move_to(pen,x,y-height/2.);
    pango_cairo_show_layout(pen,line);
    cairo_new_path(pen);
    g_object_unref(line);
}

// Convert the caller's RGBA bytes to Cairo's native premultiplied ARGB.
// No pointer into a Blood buffer survives the call.
static void draw_pixels(const uint8_t *p, size_t n, uint32_t sw, uint32_t sh, double x, double y, double w, double h, int filtered) {
    if (!p || !sw || !sh || sw>INT_MAX || sh>INT_MAX || w<=0 || h<=0 || n!=(size_t)sw*sh*4) return;
    // Cairo image surfaces accept at most 32,767 pixels per edge.
    // Convert only the visible source region. The small photo inset
    // never needs a second full-resolution RGBA image on each redraw.
    double x0,y0,x1,y1;
    cairo_clip_extents(pen,&x0,&y0,&x1,&y1);
    x0=MAX(x0,x); y0=MAX(y0,y); x1=MIN(x1,x+w); y1=MIN(y1,y+h);
    if (x1<=x0 || y1<=y0) return;
    uint32_t left=MAX(0,floor((x0-x)*sw/w)-1), top=MAX(0,floor((y0-y)*sh/h)-1);
    uint32_t cols=MIN(sw,ceil((x1-x)*sw/w)+1)-left;
    uint32_t rows=MIN(sh,ceil((y1-y)*sh/h)+1)-top;
    if (!cols || !rows) return;
    double dx=w/sw, dy=h/sh;
    uint32_t cw=MIN(cols,MIN(32767,ceil(2*scale*cols*dx)));
    uint32_t ch=MIN(rows,MIN(32767,ceil(2*scale*rows*dy)));
    cairo_surface_t *source=cairo_image_surface_create(CAIRO_FORMAT_ARGB32,cw,ch);
    if (cairo_surface_status(source)==CAIRO_STATUS_SUCCESS) {
        unsigned char *data=cairo_image_surface_get_data(source);
        int stride=cairo_image_surface_get_stride(source);
        for (uint32_t j=0;j<ch;j++) {
            uint32_t *dst=(uint32_t *)(data+(size_t)j*stride);
            size_t row=top+((2*j+1)*(uint64_t)rows)/(2*ch);
            const uint8_t *line=p+4*(row*sw+left);
            for (uint32_t i=0;i<cw;i++) {
                size_t col=cw==cols ? i : ((2*i+1)*(uint64_t)cols)/(2*cw);
                const uint8_t *rgba=line+4*col;
                uint32_t a=rgba[3];
                dst[i]=(a<<24)|(((rgba[0]*a+127)/255)<<16)|(((rgba[1]*a+127)/255)<<8)|((rgba[2]*a+127)/255);
            }
        }
        cairo_surface_mark_dirty(source);
        cairo_save(pen);
        cairo_translate(pen,x+left*dx,y+top*dy);
        cairo_scale(pen,cols*dx/cw,rows*dy/ch);
        cairo_rectangle(pen,0,0,cw,ch);
        cairo_clip(pen);
        cairo_set_source_surface(pen,source,0,0);
        cairo_pattern_set_extend(cairo_get_source(pen),CAIRO_EXTEND_PAD);
        cairo_pattern_set_filter(cairo_get_source(pen),!filtered && dx*scale>=1 ? CAIRO_FILTER_NEAREST : CAIRO_FILTER_BILINEAR);
        cairo_paint(pen);
        cairo_restore(pen);
    }
    cairo_surface_destroy(source);
}

void bst_pixels(const uint8_t *p, size_t n, uint32_t sw, uint32_t sh, double x, double y, double w, double h) {
    draw_pixels(p,n,sw,sh,x,y,w,h,0);
}

void bst_preview(const uint32_t *p, size_t n, uint32_t sw, uint32_t sh, double x, double y, double w, double h) {
    if (n<=SIZE_MAX/4) draw_pixels((const uint8_t *)p,n*4,sw,sh,x,y,w,h,1);
}

void bst_raster(const uint32_t *p, size_t n, uint32_t sw, uint32_t sh, double x, double y, double w, double h) {
    if (n<=SIZE_MAX/4) bst_pixels((const uint8_t *)p,n*4,sw,sh,x,y,w,h);
}

static uint64_t choose(uint8_t *out, size_t n, GtkFileChooserAction action, const char *title, int purpose) {
    gboolean save=action==GTK_FILE_CHOOSER_ACTION_SAVE;
    if (!out || !n || !window) return purpose>=0 ? UINT64_MAX : 0;
    clear_keys();
    GtkWidget *dialog=gtk_file_chooser_dialog_new(title,GTK_WINDOW(window),action,
        "_Cancel",GTK_RESPONSE_CANCEL,save?"_Save":"_Open",GTK_RESPONSE_ACCEPT,NULL);
    GtkFileChooser *picker=GTK_FILE_CHOOSER(dialog);
    gtk_file_chooser_set_local_only(picker,TRUE);
    if (purpose>=0) {
        gtk_file_chooser_set_create_folders(picker,purpose==2);
        if (purpose==1 || purpose==4) {
            gtk_file_chooser_set_select_multiple(picker,purpose==4);
            GtkFileFilter *filter=gtk_file_filter_new();
            gtk_file_filter_set_name(filter,"Insta360 X5 recording");
            gtk_file_filter_add_pattern(filter,"*.[iI][nN][sS][vV]");
            gtk_file_chooser_add_filter(picker,filter);
        }
        // A fresh desktop can have an empty Recent view with no active folder.
        gtk_file_chooser_set_current_folder(picker,g_get_home_dir());
        gtk_dialog_set_default_response(GTK_DIALOG(dialog),GTK_RESPONSE_ACCEPT);
    }
    if (save) {
        gtk_file_chooser_set_current_name(picker,purpose==-2?"gaussians.ply":"landmarks.ply");
    }
    gint response=gtk_dialog_run(GTK_DIALOG(dialog));
    uint64_t size=purpose>=0 && response!=GTK_RESPONSE_CANCEL && response!=GTK_RESPONSE_DELETE_EVENT ? UINT64_MAX : 0;
    if (response==GTK_RESPONSE_ACCEPT && purpose==4) {
        GSList *files=gtk_file_chooser_get_filenames(picker);
        if (files) size=0;
        for (GSList *f=files;f;f=f->next) {
            const char *name=f->data;
            size_t length=strlen(name)+1;
            if (length>n-size) {size=UINT64_MAX;break;}
            memcpy(out+size,name,length);
            size+=length;
        }
        g_slist_free_full(files,g_free);
    } else if (response==GTK_RESPONSE_ACCEPT) {
        char *path=gtk_file_chooser_get_filename(picker);
        if (path && *path) {
            size=strlen(path);
            if (out && size<=n) memcpy(out,path,size);
        }
        g_free(path);
    }
    gtk_widget_destroy(dialog);
    return size;
}

uint64_t bst_save(uint8_t *out, size_t n, uint32_t gaussians) {
    return choose(out,n,GTK_FILE_CHOOSER_ACTION_SAVE,
        gaussians?"Export Gaussian splats to a new PLY":"Export landmarks to a new PLY",gaussians?-2:-1);
}

uint64_t bst_choose_splats(uint8_t *out, size_t n) {
    return choose(out,n,GTK_FILE_CHOOSER_ACTION_OPEN,"Open BloodSplat model",-1);
}

uint64_t bst_choose_path(uint8_t *out, size_t n, uint32_t purpose) {
    if (purpose==4) return choose(out,n,GTK_FILE_CHOOSER_ACTION_OPEN,"Choose recordings from one visit",4);
    if (purpose>2) return UINT64_MAX;
    return choose(out,n,purpose==1 ? GTK_FILE_CHOOSER_ACTION_OPEN : GTK_FILE_CHOOSER_ACTION_SELECT_FOLDER,
        purpose==1 ? "Choose X5 recording" : purpose==2 ? "Choose a location for the new walk" :
        "Open solved BloodSpatial project",(int)purpose);
}

void bst_startup_error(const uint8_t *message, size_t n) {
    if (!message || !n || n>INT_MAX || !gdk_display_get_default()) return;
    GtkWidget *dialog=gtk_message_dialog_new(NULL,GTK_DIALOG_MODAL,GTK_MESSAGE_ERROR,GTK_BUTTONS_CLOSE,
                                            "%.*s",(int)n,(const char *)message);
    gtk_window_set_title(GTK_WINDOW(dialog),"BloodSpatial Studio");
    gtk_dialog_run(GTK_DIALOG(dialog));
    gtk_widget_destroy(dialog);
}
