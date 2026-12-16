# Windows offline migration qualification for #286

## Result from the owner mismatch probe

This probe used production source `5e9335105b838198a7d59f204bc7e097363afd65` on
Windows and a newly created disposable directory with the native protected,
owner-only DACL. The actual owner passed the policy. Substituting the
LocalSystem SID for the caller identity caused both inspection and cutover to
refuse before database access or the broker lock. The original security
descriptor, database file identity and contents were preserved. The probe did
not run as LocalSystem or boot Windows PE. It exercises the real DACL check
with a simulated change of caller SID and gives no result about disk or mapping
exclusion.

The current CLI derives the expected directory owner from the running Windows
principal. Booting an alternate environment therefore needs a separate answer
for an ordinary installation whose owner is a local account from the original
Windows installation. A change to that authorization boundary would require a
specific design and independent review. The qualification must preserve the
original owner and DACL throughout. Transferring ownership or granting a
maintenance account access to the profile tree would change the approved
security model.

## Candidate qualification after the authorization boundary is decided

Use one disposable ordinary Windows guest whose system image and profile are
on the same NTFS disk. Create synthetic profiles and the supported credential,
flow and history records through the pinned application. Record the system
disk and volume identities from the host and the NTFS file identity, security
descriptor and content measurements from the guest. Keep raw measurements
with the disposable fixture. Only publish equality checks and named outcomes.

1. Establish exclusions in the original guest. Close the application and
   perform a full shutdown with hibernation and Fast Startup disabled.
   Confirm from the hypervisor that the
   original system is off, rather than paused or saved. Ensure the disk has
   exactly one attachment, to the maintenance guest, and is never mapped by
   the host or another guest during the trial.
2. Boot trusted Windows maintenance media in the maintenance guest with the
   network disconnected and automatic data-disk mounting disabled. Mount only
   the known disposable target disk and verify the disk, NTFS volume and file
   identities independently of the drive letter. Record the actual Windows
   principal and verify that the supported authorization path can open the
   admitted profile without changing its owner or DACL. Stop before staging if
   the package, OS APIs or authority check fail.
3. Use one transaction owner to hold the installation lock, admitted main
   files, sidecar custody and launcher refusal through backup, both stages and
   publication. Repeat the previously observed mapped-file refusal as a
   negative control in this isolated environment. In the successful path no
   process opens the target before custody is established. Verify that a new
   competing handle or mapping is refused during custody. Repeat with absent
   sidecars, recognized existing sidecars and attempted sidecar creation.
   Record physical identity and bytes at the existing interruption checkpoints.
4. Verify the pair, guard cleanup, backup integrity and original file identity
   before releasing startup. Shut down the maintenance guest and give the
   exact disk back to the original guest. Verify that the retained old launcher
   refuses, the catalog launcher opens under the original user, known
   credentials still work in the disposable fixture, and flow definitions and
   history are readable from the operational database. Verify that interruption
   runs leave startup fenced until an explicit, exact recovery succeeds.

The test needs an isolated bootable Windows guest, a trusted maintenance
image, and an authorized operator able to move exclusively attached disposable
virtual disks. The installed workstation and its profile were outside this
probe. Microsoft documents the available boot formats, the SAN policy that
controls automount and the combination of volume serial and file identifier
used to identify an open file. It does not establish that the current Laomedo
CLI works in Windows PE or that its original profile owner can be used there.

- [Windows PE deployment formats and limits](https://learn.microsoft.com/en-us/windows-hardware/manufacture/desktop/winpe-intro?view=windows-11)
- [Windows PE storage area network policy](https://learn.microsoft.com/en-us/windows-hardware/manufacture/desktop/winpe-storage-area-network--san--policy?view=windows-11)
- [Windows FILE_ID_INFO](https://learn.microsoft.com/en-us/windows/win32/api/winbase/ns-winbase-file_id_info)
