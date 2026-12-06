/* Minimal column-major 4x4 matrix helpers (OpenGL convention, also what sceGumLoadMatrix expects). */
#ifndef PN_MAT_H
#define PN_MAT_H

void mat_identity(float m[16]);
void mat_mul(float out[16], const float a[16], const float b[16]); /* out = a * b */
void mat_perspective(float m[16], float fovy_deg, float aspect, float znear, float zfar);
void mat_ortho(float m[16], float l, float r, float b, float t, float n, float f);
void mat_look_at(float m[16], const float eye[3], const float at[3], const float up[3]);
void mat_translate_scale(float m[16], float tx, float ty, float tz, float sx, float sy, float sz);
/* Rotation about +Y by a compass yaw (clockwise from above, 0 = facing -z) then translation. */
void mat_yaw_translate(float m[16], float yaw_deg, float tx, float ty, float tz);
/* Frustum planes (a,b,c,d), inside when a*x+b*y+c*z+d >= 0, from clip = proj*view. */
void mat_frustum_planes(const float clip[16], float planes[6][4]);
/* 1 if the AABB is (at least partially) inside all planes. */
int  mat_aabb_visible(const float planes[6][4], const float bmin[3], const float bmax[3]);
/* Project a world point with clip matrix to screen (480x272, y down). Returns 0 if behind camera. */
int  mat_project(const float clip[16], float x, float y, float z, float *sx, float *sy, float *depth);

#endif
