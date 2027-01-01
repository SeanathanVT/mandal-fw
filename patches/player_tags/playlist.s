@ Library scan in playlist.ap: song titles, long names, similar names, album artists, disc numbers and track numbers.
@ Each section is named after the address it replaces.
	.syntax unified
	.cpu cortex-m3
	.thumb

	.equ RECORD_PTR, 0x200108	@ points to the 256-byte record of the song
	.equ FILE_SYSTEM, 0x200098
	.equ TRACK_TEXT, 0x8c
	.equ TRACK_NUMBER, 0x9a		@ set when the tag holds a number (M4A, WMA, ID3v1), else 0 or 0xffff
	.equ TRACK_SIZE, 10		@ nine characters. The last two bytes are free until names clears them
	.equ DISC_TEXT, 0xf8		@ the last 8 of the 12 spare bytes at the end of the record
	.equ DISC_SIZE, 8
	.equ NO_NUMBER, 0xffff		@ sorts after the numbered songs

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
	movw	r0, #TRACK_SIZE << 8 | DISC_SIZE
	strh	r0, [r1, #0x1c]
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
	movs	r0, #0
	cbnz	r2, limit
	movw	r2, #NO_NUMBER
	b	store
disc:
	add	r0, r3, #DISC_TEXT - TRACK_TEXT
	bl	number
	subs	r0, #1
	usat	r0, #6, r0
	lsls	r0, r0, #10
limit:
	usat	r2, #10, r2
	orrs	r2, r0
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

@ The reader has more room for the artist, album and genre than the record: at ARTIST, and in the part of the record that is
@ filled in after the reader returns. Shorten them into the record. r0: the result of the reader
	.equ ARTIST, 0x38
	.equ OWNER_TEXT, 0x72		@ free until the genre is stored, see guard.s
	.equ OWNER_SIZE, 26
	.equ OWNER_ROOM, 23		@ 11 letters, all that fit as UTF-16, or 7 of three bytes in UTF-8
	.equ OWNER, 0xf4		@ a number for the album artist, or 0
	.equ FREE, 0x94			@ up to OWNER
	.equ ALBUM_TEXT, 0x96		@ 58 bytes
	.equ GENRE_TEXT, 0xd0		@ 38 bytes
	.equ NAME_LEN, 28
	.equ WIDE_LETTERS, 12		@ of UTF-16 in NAME_LEN bytes, with the byte-order mark and the end
	.section .p180416b0, "ax"
	.balign	4
names:
	push	{r0, r4, r5, r6, r7, lr}
	ldr	r4, =RECORD_PTR
	ldr	r4, [r4]
	@ A number for the album artist, whose text gives way to the genre. It is the same for each encoding of the text
	movs	r7, #0
	cbz	r0, 3f
	add	r1, r4, #OWNER_TEXT
	movs	r3, #OWNER_ROOM
	movs	r5, #1
	ldrh	r0, [r1]
	movw	r6, #0xfeff
	cmp	r0, r6
	itt	eq
	addeq	r1, #2
	moveq	r5, #2
2:	ldrb	r0, [r1]
	movs	r6, #1			@ bytes of the letter in UTF-8
	cmp	r5, #2
	it	eq
	ldrheq	r0, [r1]
	cbz	r0, 3f
	beq	5f
4:	ldrb	r2, [r1, #1]		@ of UTF-8, only the bits that UTF-16 has in its low byte count
	lsr	ip, r2, #6
	cmp	ip, #2
	bne	6f
	bfi	r2, r0, #6, #26
	mov	r0, r2
	adds	r1, #1
	adds	r6, #1
	b	4b
5:	cmp	r0, #0x800
	it	hs
	movhs	r6, #3
	lsrs	r2, r0, #10
	cmp	r2, #0xd800 >> 10	@ the first half of a letter with two units: the second has its low byte
	beq	7f
	cmp	r2, #0xdc00 >> 10
	it	eq
	moveq	r6, #4
6:	cmp	r6, #2
	it	lo
	movlo	r6, #2
	subs	r3, r6
	blo	3f
	cmp	r0, #' '		@ only some parsers drop the spaces at the ends
	beq	7f
	and	r0, #0xdf		@ small letters are capitals
	add	r7, r7, r7, lsl #5
	eors	r7, r0
7:	add	r1, r5
	b	2b
3:	mov	ip, r7
	add	r0, r4, #ARTIST
	mov	r1, r0
	bl	name
	add	r1, r4, #ALBUM_TEXT
	bl	name
	add	r1, r4, #GENRE_TEXT
	bl	name
	add	r0, r4, #FREE
	movs	r1, #(OWNER - FREE) / 4
	movs	r2, #0
1:	str	r2, [r0], #4
	subs	r1, #1
	bne	1b
	str	ip, [r0]		@ at OWNER
	pop	{r0, r4, r5, r6, r7, lr}
	cbz	r0, 2f
	movs	r0, #1			@ unchanged
	bx	lr
2:	b	names + 0x180411e2 - 0x180416b0	@ unchanged

@ Copy the name at r1 to r0, which moves on by NAME_LEN. UTF-16 becomes one-byte text up to the first letter that is not ASCII,
@ unless UTF-16 shows as many letters.
name:
	movs	r5, #1			@ bytes for each step
	movs	r6, #NAME_LEN - 1	@ steps
	ldrh	r2, [r1]
	movw	r3, #0xfeff
	cmp	r2, r3
	bne	copy
	mov	r3, #-1			@ counts the ASCII letters. text.s uses UTF-16 only for a text with another one
1:	adds	r3, #1
	add	r7, r1, r3, lsl #1
	ldrh	r2, [r7, #2]
	subs	r2, #1			@ also stops at the end
	cmp	r2, #0x7f
	blo	1b
	cmp	r3, #WIDE_LETTERS
	bhi	4f
	movs	r6, #2 + 2 * WIDE_LETTERS
	b	copy
4:	mov	r6, r3
	movs	r5, #2
	adds	r1, #2
copy:
	movs	r3, #0
1:	movs	r2, #0
	cmp	r3, r6
	bhs	2f
	ldrb	r2, [r1]
	add	r1, r5
2:	strb	r2, [r0], #1
	adds	r3, #1
	cmp	r3, #NAME_LEN
	blo	1b
	bx	lr
	.pool

@ Copy the album artist from a comment of an Ogg or FLAC file. guard.s calls it. r0: the track text, r1: the comment, r2: its size
	.org	0x104
comment:
	push	{r4, lr}
	adr	r4, comment_name
1:	subs	r2, #1
	bls	3f
	ldrb	r3, [r1], #1
	ands	r3, #~0x20		@ a space or a small letter
	beq	1b
	ldrb	ip, [r4], #1
	cmp	r3, ip
	bne	3f
	cmp	r3, #'=' & ~0x20
	bne	1b
	subs	r0, #TRACK_TEXT - OWNER_TEXT
	cmp	r2, #OWNER_SIZE - 1
	it	hi
	movhi	r2, #OWNER_SIZE - 1
2:	ldrb	r3, [r1], #1
	strb	r3, [r0], #1
	subs	r2, #1
	bne	2b
	strb	r2, [r0]
3:	pop	{r4, pc}
	.balign	4
comment_name:
	.ascii	"ALBUMARTIST"
	.byte	'=' & ~0x20

@ Stock sorts and groups albums, artists and genres by the first 8 letters. After each of these sorts, sort the songs with the
@ same 8 letters by the whole name, and albums with one name by the number of the album artist. Give them new keys. The code
@ after the call only checks whether two keys are equal.
@ r4: address of the keys, 8 bytes for each song
	.equ STATE, 0x200090		@ and the offsets of the scan's variables
	.equ CODE_PAGE, 0x01
	.equ NEXT_SECTOR, 0x02		@ of the library file
	.equ LIBRARY, 0x04
	.equ FILE_SYSTEM_OFFSET, FILE_SYSTEM - STATE
	.equ FIRST_SECTOR, 0x10		@ of the records in the library file
	.equ SONGS, 0x18
	.equ ORDER, 0x5c		@ points to the sorted song numbers
	.equ SECTOR, 0x126000		@ 8 KB for the result of the next step, unused until then
	.equ NAMES, 512			@ from SECTOR
	.equ ENTRY, 32			@ a name, and the number of the album artist
	@ shortcut: 239 names with the same 8 letters, and the others share one entry. More needs other memory
	.equ MAX_NAMES, 239
	.equ ALBUM, 0x54
	.section .p180815e0, "ax"
	.balign	4
similar:
	movs	r2, #ALBUM
	b	1f
	movs	r2, #ARTIST
	b	1f
	movs	r2, #0x70		@ genre
1:	push	{r4, r5, r6, r7, r8, r9, r10, r11, lr}
	sub	sp, #12
	mov	r5, r4
	mov	r10, r2
	ldr	r0, =STATE
	ldr	r4, [r0, #ORDER]
	mov	r11, #SECTOR
	bl	similar + 0x1808157c - 0x180815e0	@ the call that this one replaces
	movs	r7, #0

@ r4: song order, r5: keys, r6 and r7: first and end of the songs with one key, r9: number of names, r10: field in the record
group:
	mov	r6, r7
	ldr	r0, =STATE
	ldrh	r8, [r0, #SONGS]
	cmp	r6, r8
	bhs	done
1:	adds	r7, #1
	cmp	r7, r8
	bhs	2f
	add	r0, r4, r6, lsl #1
	add	r1, r4, r7, lsl #1
	movs	r2, #8
	ldr	r3, =0x1cc10e81		@ compare the keys of two songs
	blx	r3
	cmp	r0, #0
	beq	1b
2:	subs	r0, r7, r6
	cmp	r0, #2
	blo	group
	ldrh	r0, [r4, r6, lsl #1]
	add	r0, r5, r0, lsl #3
	ldrb	r0, [r0, #7]
	cbnz	r0, 1f
	cmp	r10, #ALBUM
	bne	group			@ the key holds the whole name
1:

	mov	r9, #0
	mov	r8, r6
read:
	bl	similar + 0x1808157c - 0x180815e0
	ldr	r0, =STATE
	ldrh	r1, [r0, #FIRST_SECTOR]
	ldrh	r3, [r4, r8, lsl #1]
	add	r1, r1, r3, lsr #1
	bl	seek
	movs	r0, #0xd
	mov	r1, r11
	mov	r2, #512
	bl	file
	@ Read the name as one-byte text, in capitals and with zeros after its end
	ldrh	r3, [r4, r8, lsl #1]
	and	r1, r3, #1
	add	r1, r10, r1, lsl #8
	add	r1, r11
	add	r0, r11, r9, lsl #5
	add	r0, r0, #NAMES
	str	r0, [sp, #8]
	ldr	r3, [r1, #OWNER - ALBUM]
	lsls	r3, r3, #8
	cmp	r10, #ALBUM
	it	ne
	movne	r3, #0
	str	r3, [r0, #NAME_LEN]
	movs	r3, #NAME_LEN - 1
	ldr	r2, =STATE
	ldrb	r2, [r2, #CODE_PAGE]
	ldr	r12, =0x1880190d
	blx	r12
	ldr	r1, [sp, #8]
	movs	r2, #NAME_LEN - 1
	movs	r3, #0xff
1:	ldrb	r0, [r1]
	ands	r0, r3
	it	eq
	moveq	r3, #0
	sub	r12, r0, #'a'
	cmp	r12, #26
	it	lo
	sublo	r0, #'a' - 'A'
	strb	r0, [r1], #1
	subs	r2, #1
	bne	1b
	strb	r2, [r1]
	@ Look it up
	mov	r12, #0
1:	cmp	r12, r9
	beq	2f
	mov	r0, r12
	mov	r1, r9
	bl	compare
	beq	3f
	@ Only the album artists differ if the comparison got that far. A song without one joins the first album of its name
	subs	r0, #1
	and	r2, r0, #NAME_LEN
	cmp	r2, #NAME_LEN
	bne	4f
	bic	r0, #3
	ldr	r2, [r0]
	ldr	r3, [sp, #8]
	ldr	r3, [r3, #NAME_LEN]
	cbz	r3, 3f
	cbnz	r2, 4f
	str	r3, [r0]
	b	3f
4:	add	r12, #1
	b	1b
2:	cmp	r9, #MAX_NAMES
	it	lo
	addlo	r9, #1
3:	@ The new key: 1, the group in three digits, the number of the name. No letter, which the sort would turn into a capital
	lsrs	r0, r6, #8
	ubfx	r1, r6, #4, #4
	orr	r0, r0, r1, lsl #8
	and	r1, r6, #15
	orr	r0, r0, r1, lsl #16
	lsls	r0, r0, #8
	add	r0, r0, #0x01010101
	ldrh	r3, [r4, r8, lsl #1]
	add	r3, r5, r3, lsl #3
	str	r0, [r3]
	str	r12, [r3, #4]
	add	r8, #1
	cmp	r8, r7
	blo	read
	cmp	r9, #2
	blo	group

	@ Replace the number of the name by its place in the alphabet, in two digits
	movs	r0, #0xff
	movw	r1, #NAMES + ENTRY * MAX_NAMES
	strb	r0, [r11, r1]		@ the names without a number come last
	mov	r8, r6
place:
	bl	similar + 0x1808157c - 0x180815e0
	ldrh	r3, [r4, r8, lsl #1]
	add	r3, r5, r3, lsl #3
	str	r3, [sp, #8]
	mov	r12, #0			@ number of a name, and from bit 16 how many come before this one
1:	uxth	r0, r12
	ldr	r1, [sp, #8]
	ldrb	r1, [r1, #4]
	bl	compare
	it	lo
	addlo	r12, #0x10000
	add	r12, #1
	uxth	r0, r12
	cmp	r0, r9
	blo	1b
	lsr	r0, r12, #20
	ubfx	r1, r12, #16, #4
	orr	r0, r0, r1, lsl #8
	addw	r0, r0, #0x101
	ldr	r3, [sp, #8]
	str	r0, [r3, #4]
	add	r8, #1
	cmp	r8, r7
	blo	place
	movs	r2, #2
	movs	r3, #8
	strd	r2, r3, [sp]
	mov	r3, r5
	subs	r1, r7, r6
	add	r0, r4, r6, lsl #1
	bl	similar + 0x18081572 - 0x180815e0	@ sort
	b	group
done:
	ldr	r0, =STATE
	ldrh	r1, [r0, #NEXT_SECTOR]
	bl	seek
	add	sp, #12
	pop	{r4, r5, r6, r7, r8, r9, r10, r11, pc}

@ r1: sector
seek:
	lsls	r1, r1, #9
	movs	r2, #0
	movs	r0, #0xb
@ r0: function, r1 and r2: its arguments. Uses the caller's [sp]
file:
	str	r0, [sp]
	ldr	r0, =STATE
	ldr	r3, [r0, #LIBRARY]
	ldr	r0, [r0, #FILE_SYSTEM_OFFSET]
	ldr	r12, =0x11043f		@ the file system call
	bx	r12

@ Compare entries number r0 and r1. Returns r0: behind the last byte compared. Keeps r4 to r12
compare:
	add	r0, r11, r0, lsl #5
	add	r1, r11, r1, lsl #5
	add	r0, r0, #NAMES
	add	r1, r1, #NAMES
1:	ldrb	r2, [r0], #1
	ldrb	r3, [r1], #1
	cmp	r2, r3
	bne	2f
	tst	r0, #ENTRY - 1		@ keeps the carry flag
	bne	1b
2:	bx	lr
	.pool

@ Stock keeps one byte of the sort number of each song. Use all of it, from the library, for the sort within the albums.
	.equ SORT_KEYS, 0x128000	@ free from the sort by title to the one within the albums
	.equ TITLE_KEYS, 0x1c		@ from STATE: points to the place of each title in the alphabet
	.section .p18081436, "ax"
	.balign	4
call_keys:
	movw	r3, #:lower16:0x1cc10e29	@ keys
	movt	r3, #:upper16:0x1cc10e29
	blx	r3
	b	call_keys + 0x18081456 - 0x18081436
	.org	0x18
	ldr	r4, [pc, #0x84]		@ unchanged
	b	call_keys

@ Compare the songs whose numbers are at r0 and r1. The sign of r0 is the result
	.section .p1cc10e00, "ax"
	.balign	4
	ldrh	r0, [r0]
	ldrh	r1, [r1]
	ldr	r2, =SORT_KEYS
	ldrh	r3, [r2, r0, lsl #1]
	ldrh	r2, [r2, r1, lsl #1]
	subs	r3, r2
	bne	1f
	ldr	r2, =STATE
	ldr	r2, [r2, #TITLE_KEYS]
	ldrh	r3, [r2, r0, lsl #1]
	ldrh	r2, [r2, r1, lsl #1]
	subs	r3, r2
1:	mov	r0, r3
	bx	lr
	.balign	4
	.org	0x28
keys:
	push	{r2, r3, r4, r5, r6, lr}
	ldr	r4, =STATE
	mov	r6, #SECTOR
	ldrh	r1, [r4, #FIRST_SECTOR]
	lsls	r1, r1, #9
	movs	r2, #0
	movs	r0, #0xb		@ seek
	bl	library
	movs	r5, #0
1:	ldrh	r0, [r4, #SONGS]
	cmp	r5, r0
	bhs	2f
	movs	r0, #0xd		@ read two records
	mov	r1, r6
	mov	r2, #512
	bl	library
	ldrh	r0, [r6, #TRACK_NUMBER]
	ldrh	r1, [r6, #0x100 + TRACK_NUMBER]
	orr	r0, r0, r1, lsl #16
	ldr	r1, =SORT_KEYS
	str	r0, [r1, r5, lsl #1]
	adds	r5, #2
	b	1b
2:	pop	{r2, r3, r4, r5, r6, pc}

@ r0: function, r1 and r2: its arguments. Uses the caller's [sp]
library:
	str	r0, [sp]
	ldr	r3, [r4, #LIBRARY]
	ldr	r0, [r4, #FILE_SYSTEM_OFFSET]
	ldr	ip, =0x11043f		@ the file system call
	bx	ip
	.pool
