// SPDX-License-Identifier: Apache-2.0
#pragma once
#define DISALLOW_COPY_AND_ASSIGN(TypeName) TypeName(const TypeName&)=delete; TypeName& operator=(const TypeName&)=delete
#define DISALLOW_IMPLICIT_CONSTRUCTORS(TypeName) TypeName()=delete; DISALLOW_COPY_AND_ASSIGN(TypeName)
