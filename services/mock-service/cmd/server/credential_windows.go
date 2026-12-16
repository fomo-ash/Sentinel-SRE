package main

import (
	"unsafe"

	"golang.org/x/sys/windows"
)

var (
	securityDLL       = windows.NewLazySystemDLL("advapi32.dll")
	getACLInformation = securityDLL.NewProc("GetAclInformation")
	getACE            = securityDLL.NewProc("GetAce")
)

func privateCredentialPath(path string) bool {
	filename, err := windows.UTF16PtrFromString(path)
	if err != nil {
		return false
	}
	attributes, err := windows.GetFileAttributes(filename)
	if err != nil || attributes&windows.FILE_ATTRIBUTE_REPARSE_POINT != 0 {
		return false
	}
	descriptor, err := windows.GetNamedSecurityInfo(path, windows.SE_FILE_OBJECT,
		windows.OWNER_SECURITY_INFORMATION|windows.DACL_SECURITY_INFORMATION)
	if err != nil {
		return false
	}
	owner, _, err := descriptor.Owner()
	if err != nil {
		return false
	}
	user, err := windows.GetCurrentProcessToken().GetTokenUser()
	if err != nil || (!owner.Equals(user.User.Sid) && owner.String() != "S-1-5-32-544") {
		return false
	}
	acl, _, err := descriptor.DACL()
	return err == nil && acl != nil && accountOnlyACL(acl, user.User.Sid.String())
}

func accountOnlyACL(acl *windows.ACL, owner string) bool {
	var info struct{ count, used, free uint32 }
	// GetAclInformation class 2 returns the number and size of ACEs.
	ok, _, _ := getACLInformation.Call(uintptr(unsafe.Pointer(acl)),
		uintptr(unsafe.Pointer(&info)), unsafe.Sizeof(info), 2)
	if ok == 0 {
		return false
	}
	for i := uint32(0); i < info.count; i++ {
		var ace *struct {
			kind, flags byte
			size        uint16
			mask, sid   uint32
		}
		ok, _, _ := getACE.Call(uintptr(unsafe.Pointer(acl)), uintptr(i), uintptr(unsafe.Pointer(&ace)))
		// Recognize standard allow and deny ACEs and fail closed on other formats.
		if ok == 0 || ace == nil || ace.kind > 1 || ace.size < 16 {
			return false
		}
		sid := (*windows.SID)(unsafe.Pointer(&ace.sid)).String()
		if sid != owner && sid != "S-1-5-18" && sid != "S-1-5-32-544" {
			return false
		}
	}
	return true
}
