/* Desktop: there is no sceUsbGps. */
#include "gps.h"
#include <stdio.h>
int gpsusb_start(char *status, int n) { snprintf(status, n, "USB GPS not available on desktop"); return -1; }
int gpsusb_poll(GpsFix *f, char *status, int n) { (void)f; (void)status; (void)n; return 0; }
void gpsusb_stop(void) {}
