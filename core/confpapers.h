#ifndef CONFPAPERS_H
#define CONFPAPERS_H
#include <stdint.h>
#include <stddef.h>
#ifdef __cplusplus
extern "C" {
#endif
typedef struct acp_handle acp_handle;
uint32_t acp_abi(void);
acp_handle *acp_new(void);
/* One caller per handle. Fill the entire reservation with UTF-8 command
   bytes followed by the optional payload. Views expire at the next write.
   The session owns both buffers. A null pointer or zero length is an error. */
uint8_t *acp_reserve(acp_handle *handle, size_t len);
size_t acp_run(acp_handle *handle, size_t command_len);
const uint8_t *acp_output(const acp_handle *handle);
void acp_free(acp_handle *handle);
#ifdef __cplusplus
}
#endif
#endif
