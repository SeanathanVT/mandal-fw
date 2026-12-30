@ Library scan in playlist.ap: song titles, disc numbers and track numbers.
@ Each section is named after the address it replaces.
	.syntax unified
	.cpu cortex-m3
	.thumb

	.equ RECORD_PTR, 0x200108	@ points to the 256-byte record of the song
	.equ FILE_SYSTEM, 0x200098
	.equ TRACK_TEXT, 0x8c
	.equ TRACK_NUMBER, 0x9a		@ set when the tag holds a number (M4A, WMA, ID3v1), else 0 or 0xffff
	.equ DISC_TEXT, 0xf4		@ 8 of the 12 spare bytes at the end of the record
	.equ TRACKS_PER_DISC, 36
	.equ KEY_FILE, 0x2000c4
	.equ TRACK_KEYS, 0x133000	@ one byte for each song, 2,048 at a time

@ The scan fetches the file name into the title a second time. Do that only for an empty title.
	.section .p18041004, "ax"
	.balign	4
	push	{r3, lr}
	ldr	r0, [pc, #0x17c]	@ =RECORD_PTR
	ldr	r1, [r0]
	ldrb	r0, [r1]
	cbnz	r0, 1f
	movs	r0, #2
	str	r0, [sp]
	movs	r3, #0
	movs	r2, #0x1c
	ldr	r0, [pc, #0x170]	@ =the file system handle
	ldr	r0, [r0]
	bl	. + 0x18041620 - 0x1804101a	@ the file system call
	nop
	nop
1:	ldr	r0, [pc, #0x160]	@ unchanged

@ Give the tag reader a buffer for its spare field. r1 points to the reader's fields.
	.section .p18041270, "ax"
	.balign	4
	ldr	r0, [pc, #0x114]	@ =RECORD_PTR
	ldr	r0, [r0]
	adds	r0, #TRACK_TEXT
	str	r0, [r1, #0x14]
	adds	r0, #DISC_TEXT - TRACK_TEXT
	str	r0, [r1, #0x10]
	movs	r0, #8
	strb	r0, [r1, #0x1d]
	strb	r0, [r1, #0x1c]
	b	. + 0x4c		@ unchanged

@ Work out the sort key within an album. Replaces a digit parser that cannot read UTF-16.
@ Ends the function at 0x18041004, which has pushed {r3, lr}.
	.section .p180410a4, "ax"
	.balign	4
base:
	ldr	r3, =RECORD_PTR
	ldr	r3, [r3]
	adds	r3, #TRACK_TEXT
	ldrh	r2, [r3, #TRACK_NUMBER - TRACK_TEXT]
	subs	r1, r2, #1
	movw	r0, #0xfffe
	cmp	r1, r0
	blo	disc
	mov	r0, r3
	bl	number
	mov	r2, r0
	cbnz	r2, disc
	@ No track tag: use the digits that start the file name
	push	{r3}
	sub	sp, #44
	movs	r0, #2
	str	r0, [sp]
	movs	r3, #0
	movs	r2, #16
	add	r1, sp, #8
	ldr	r0, =FILE_SYSTEM
	ldr	r0, [r0]
	bl	base + 0x18041620 - 0x180410a4	@ the file system call
	add	r0, sp, #8
	bl	number
	add	sp, #44
	pop	{r3}
	mov	r2, r0
	cbnz	r2, limit
	movs	r2, #255		@ after the numbered songs
	b	store
disc:
	add	r0, r3, #DISC_TEXT - TRACK_TEXT
	bl	number
	cmp	r0, #1
	bls	limit
	@ shortcut: the key is one byte, so discs mix if one before the last has over 36 tracks
	subs	r0, #1
	movs	r1, #TRACKS_PER_DISC
	mla	r2, r0, r1, r2
limit:
	cmp	r2, #254
	it	hi
	movhi	r2, #254
store:
	strh	r2, [r3, #TRACK_NUMBER - TRACK_TEXT]
	pop	{r3, pc}

@ r0: the leading digits of the text at r0, in one-byte text or UTF-16 with a byte-order mark
number:
	push	{r4, r5, lr}
	movs	r4, #1
	movs	r5, #0
	ldrh	r1, [r0]
	movw	ip, #0xfeff
	cmp	r1, ip
	itt	eq
	addeq	r0, #2
	moveq	r4, #2
1:	ldrb	r1, [r0]
	subs	r1, #'0'
	cmp	r1, #9
	bhi	2f
	add	r5, r5, r5, lsl #2
	add	r5, r1, r5, lsl #1
	add	r0, r4
	b	1b
2:	mov	r0, r5
	pop	{r4, r5, pc}
	.pool

@ The last block of artist keys is written here. Stock never writes the last block of track numbers of a library with
@ over 2,048 songs, and sorts by what an earlier scan left there. r0 to r3: the arguments of the write, r4: 8 bytes for each song in the block.
	.section .p18041694, "ax"
	.balign	4
flush:
	push	{r4, lr}
	bl	flush + 0x18041652 - 0x18041694
	lsrs	r2, r4, #3
	ldr	r1, =TRACK_KEYS
	ldr	r0, =KEY_FILE
	ldr	r0, [r0]
	bl	flush + 0x18041652 - 0x18041694
	pop	{r4, pc}
	.pool
