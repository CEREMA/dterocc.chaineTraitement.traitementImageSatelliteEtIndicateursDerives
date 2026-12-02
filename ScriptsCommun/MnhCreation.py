#! /usr/bin/env python
# -*- coding: utf-8 -*-

#############################################################################################################################################
# Copyright (©) CEREMA/DTerOCC/DT/OSECC  All rights reserved.                                                                               #
#############################################################################################################################################

#############################################################################################################################################
#                                                                                                                                           #
# SCRIPT QUI CREER UN MNH A PARTIR DE DONNEES MNT ET MNS (FICHIERS OU ARCHIVES)                                                             #
#                                                                                                                                           #
#############################################################################################################################################
"""
Nom de l'objet : MnhCreation.py
Description :
-------------
Objectif : Créer un fichier raster de MNH (Model Numerique de Hauteur)
Rq : utilisation des OTB Applications : otbcli_BandMath, otbcli_Rasterization, otbcli_Superimpose
        - les valeurs possibles pour le paramètre 'zone' sont : "FXX" / "GLP" / "MTQ" / "GUF" / "REU" / "MYT" / "SPM" / "BLM" / "MAF"
            correspondant respectivement à : France Métropolitaine (EPSG 2154) / Guadeloupe (EPSG 5490) / Martinique (EPSG 5490) / Guyane (EPSG 2972) / Réunion (EPSG 2975) / Mayotte (EPSG 4471) / Saint-Pierre-et-Miquelon (EPSG 4467) / Saint-Barthélemy (EPSG 5490) / Saint-Martin (EPSG 5490)

Date de creation : 1/06/2018
----------
Histoire :
----------
Modifications :
    - 22/04/2024 : ajout fonction createMnhFromMnsCorrel() pour générer un MNH à partir du MNS Correl (image_mns_input et image_mnt_input sont des répertoires où sont stockées les archives MNS Correl et RGE ALTI 1M)
    - 20/02/2025 : ajout fonction createMnhFromLidarHd() pour générer un MNH à partir de nuages de points LiDAR HD (lhd_directory_list est une liste de répertoires où sont stockées les nuages de points LiDAR HD)
    - 26/02/2025 : parallélisation des scripts createMnhFromMnsCorrel() et createMnhFromLidarHd() avec ajout d'un paramètre 'nb_cpus' permettant de choisir les ressources à utiliser.
    - 30/07/2026 : Pour la fonction createMnhFromLidarHd() ajout la posiblité de créer une image OCS à partir des information de classication des points du LidarHD.
A Reflechir/A faire :

"""

# Import des bibliothèques Python
from __future__ import print_function
from builtins import input
import os,sys,glob,argparse,string,math,datetime,subprocess,threading,psutil,time
import laspy
from osgeo import ogr
from concurrent.futures import ThreadPoolExecutor
from Lib_display import bold,black,red,green,yellow,blue,magenta,cyan,endC,displayIHM
from Lib_log import timeLine
from Lib_operator import getNumberCPU
from Lib_file import removeFile, removeVectorFile, cleanTempData, deleteDir, read7zArchiveStructure
from Lib_postgis import openConnection, getData, closeConnection
from Lib_text import readTextFileBySeparator, writeTextFile
from Lib_raster import getNodataValueImage, countPixelsOfValue, cutImageByVector, createBinaryMask, rasterizeBinaryVector, rasterizeVector, getEmpriseImage, getPixelWidthXYImage, getProjectionImage
from Lib_vector import cutoutVectors, fusionVectors, addNewFieldVector, getAttributeValues, setAttributeIndexValuesList, filterSelectDataVector, getProjection, getGeomPolygons
from Lib_saga import fillNodata
from MacroSamplesCreation import createMacroSamples
from CrossingVectorRaster import statisticsVectorRaster

# debug = 0 : affichage minimum de commentaires lors de l'execution du script
# debug = 1 : affichage intermédiaire de commentaires lors de l'execution du script
# debug = 2 : affichage supérieur de commentaires lors de l'execution du script etc...
debug = 3
max_threads = 100  # Limite à 100 threads simultanés (pour éviter des erreurs liées à un trop grand nombre de fichiers ouverts simultanément)
thread_limiter = threading.BoundedSemaphore(max_threads)


###########################################################################################################################################
# CLASSE SubprocessThread()                                                                                                          #
###########################################################################################################################################

class SubprocessThread(threading.Thread):
    def __init__(self, command):
        super().__init__()
        self.command = command
        self.stdout = None
        self.stderr = None

    def run(self):
        with thread_limiter:
            process = subprocess.Popen(
                self.command,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                shell=True
            )
            self.stdout, self.stderr = process.communicate()


###########################################################################################################################################
# FONCTION createMnh()                                                                                                                    #
###########################################################################################################################################
def createMnh(vector_emprise_input, image_mns_input, image_mnt_input, image_threshold_input, image_mnh_output, automatic, bd_road_vector_input_list, bd_road_buff_list, sql_road_expression_list, bd_build_vector_input_list, height_bias, threshold_bd_value, threshold_delta_h, mode_interpolation, method_interpolation, interpolation_bco_radius, simplify_vector_param, epsg, no_data_value, ram_otb, path_time_log, format_raster='GTiff', format_vector='ESRI Shapefile', extension_raster=".tif", extension_vector=".shp", save_results_intermediate=False, overwrite=True):
    """
    # ROLE:
    #     Creation d'un raster de données MNH (Model Numerique de Hauteur)
    #     A partir des rasters MNS et MNT plus données vecteur BDTopo route et bati
    #
    # ENTREES DE LA FONCTION :
    #     vector_emprise_input : le vecteur d'emprise de la zone d'etude
    #     image_mns_input : l'image MNS d'entrée qui servira de base pour la resolution et la creation du MNH
    #     image_mnt_input : l'image MNT d'entrée à soustraire au MNS
    #     image_threshold_input : l'image de seuillage d'entrée qui servira de filtre pour la bd route (en generale le NDVI)
    #     image_mnh_output : l'image MNH raster de sortie
    #     automatic : Selection mode entierement automatique ou verification des polygones par utilisateur en dehors de l'application
    #     bd_road_vector_input_list :  liste des vecteurs de la bd route
    #     bd_road_buff_list : liste des valeurs des buffers associés au traitement à appliquer aux vecteurs de bd routes
    #     sql_road_expression_list : liste d'expression sql pour le filtrage des fichiers vecteur de bd routes
    #     bd_build_vector_input_list : liste des vecteurs de la bd bati
    #     height_bias : valeur du biais pour le calcul du MNH
    #     threshold_bd_value : valeur de seuillage de l'image de filtrage
    #     threshold_delta_h : valeur de seuillage des bati a utilisié delta entre la heuteur des bati et le MNH
    #     mode_interpolation : mode d'interpollation
    #     method_interpolation : algo d'interpolation utilisé
    #     interpolation_bco_radius : parametre radius pour l'interpolation bicubic
    #     simplify_vector_param : parmetre de simplification des polygones
    #     epsg : EPSG des fichiers de sortie utilisation de la valeur des fichiers d'entrée si la valeur = 0
    #     no_data_value : Valeur des pixels sans données pour les rasters
    #     ram_otb : memoire RAM disponible pour les applications OTB
    #     path_time_log : le fichier de log de sortie
    #     format_raster : Format de l'image de sortie, par défaut : GTiff
    #     format_vector : format du fichier vecteur. Optionnel, par default : 'ESRI Shapefile'
    #     extension_raster : extension des fichiers raster de sortie, par defaut = '.tif'
    #     extension_vector : extension du fichier vecteur de sortie, par defaut = '.shp'
    #     save_results_intermediate : fichiers de sorties intermediaires nettoyees, par defaut = False
    #     overwrite : écrase si un fichier existant a le même nom qu'un fichier de sortie, par defaut a True
    #
    # SORTIES DE LA FONCTION :
    #    un raster MNH issu de la difference des fichiers d'entrée MNS par MNT plus des ameliorations
    #
    """

    # Mise à jour du Log
    starting_event = "createMnh() : MNH creation starting : "
    timeLine(path_time_log,starting_event)

    print(endC)
    print(bold + green + "## START : MNH CREATION" + endC)
    print(endC)

    if debug >= 2:
        print(bold + green + "createMnh() : Variables dans la fonction" + endC)
        print(cyan + "createMnh() : " + endC + "vector_emprise_input : " + str(vector_emprise_input) + endC)
        print(cyan + "createMnh() : " + endC + "image_mns_input : " + str(image_mns_input) + endC)
        print(cyan + "createMnh() : " + endC + "image_mnt_input : " + str(image_mnt_input) + endC)
        print(cyan + "createMnh() : " + endC + "image_threshold_input : " + str(image_threshold_input) + endC)
        print(cyan + "createMnh() : " + endC + "image_mnh_output : " + str(image_mnh_output) + endC)
        print(cyan + "createMnh() : " + endC + "automatic : " + str(automatic) + endC)
        print(cyan + "createMnh() : " + endC + "bd_road_vector_input_list : " + str(bd_road_vector_input_list) + endC)
        print(cyan + "createMnh() : " + endC + "bd_road_buff_list : " + str(bd_road_buff_list) + endC)
        print(cyan + "createMnh() : " + endC + "sql_road_expression_list : " + str(sql_road_expression_list) + endC)
        print(cyan + "createMnh() : " + endC + "bd_build_vector_input_list : " + str(bd_build_vector_input_list) + endC)
        print(cyan + "createMnh() : " + endC + "height_bias : " + str(height_bias) + endC)
        print(cyan + "createMnh() : " + endC + "threshold_bd_value : " + str(threshold_bd_value) + endC)
        print(cyan + "createMnh() : " + endC + "threshold_delta_h : " + str(threshold_delta_h) + endC)
        print(cyan + "createMnh() : " + endC + "mode_interpolation : " + str(mode_interpolation) + endC)
        print(cyan + "createMnh() : " + endC + "method_interpolation : " + str(method_interpolation) + endC)
        print(cyan + "createMnh() : " + endC + "interpolation_bco_radius : " + str(interpolation_bco_radius) + endC)
        print(cyan + "createMnh() : " + endC + "simplify_vector_param : " + str(simplify_vector_param) + endC)
        print(cyan + "createMnh() : " + endC + "epsg : " + str(epsg) + endC)
        print(cyan + "createMnh() : " + endC + "no_data_value : " + str(no_data_value) + endC)
        print(cyan + "createMnh() : " + endC + "ram_otb : " + str(ram_otb) + endC)
        print(cyan + "createMnh() : " + endC + "path_time_log : " + str(path_time_log) + endC)
        print(cyan + "createMnh() : " + endC + "format_raster : " + str(format_raster) + endC)
        print(cyan + "createMnh() : " + endC + "format_vector : " + str(format_vector) + endC)
        print(cyan + "createMnh() : " + endC + "extension_raster : " + str(extension_raster) + endC)
        print(cyan + "createMnh() : " + endC + "extension_vector : " + str(extension_vector) + endC)
        print(cyan + "createMnh() : " + endC + "save_results_intermediate : " + str(save_results_intermediate) + endC)
        print(cyan + "createMnh() : " + endC + "overwrite : " + str(overwrite) + endC)

    # LES CONSTANTES
    PRECISION = 0.0000001

    CODAGE_8B = "uint8"
    CODAGE_F = "float"

    SUFFIX_CUT = "_cut"
    SUFFIX_CLEAN = "_clean"
    SUFFIX_SAMPLE = "_sample"
    SUFFIX_MASK = "_mask"
    SUFFIX_TMP = "_tmp"
    SUFFIX_MNS = "_mns"
    SUFFIX_MNT = "_mnt"
    SUFFIX_ROAD = "_road"
    SUFFIX_BUILD = "_build"
    SUFFIX_RASTER = "_raster"
    SUFFIX_VECTOR = "_vector"

    # DEFINIR LES REPERTOIRES ET FICHIERS TEMPORAIRES
    repertory_output = os.path.dirname(image_mnh_output)
    basename_mnh = os.path.splitext(os.path.basename(image_mnh_output))[0]

    sub_repertory_raster_temp = repertory_output + os.sep + basename_mnh + SUFFIX_RASTER + SUFFIX_TMP
    sub_repertory_vector_temp = repertory_output + os.sep + basename_mnh + SUFFIX_VECTOR + SUFFIX_TMP
    cleanTempData(sub_repertory_raster_temp)
    cleanTempData(sub_repertory_vector_temp)

    basename_vector_emprise = os.path.splitext(os.path.basename(vector_emprise_input))[0]
    basename_mns_input = os.path.splitext(os.path.basename(image_mns_input))[0]
    basename_mnt_input = os.path.splitext(os.path.basename(image_mnt_input))[0]

    image_mnh_tmp = sub_repertory_raster_temp + os.sep + basename_mnh + SUFFIX_TMP + extension_raster
    image_mnh_road = sub_repertory_raster_temp + os.sep + basename_mnh + SUFFIX_ROAD + extension_raster

    vector_bd_bati_temp = sub_repertory_vector_temp + os.sep + basename_mnh + SUFFIX_BUILD + SUFFIX_TMP + extension_vector
    vector_bd_bati = repertory_output + os.sep + basename_mnh + SUFFIX_BUILD + extension_vector
    raster_bd_bati = sub_repertory_vector_temp + os.sep + basename_mnh + SUFFIX_BUILD + extension_raster
    removeVectorFile(vector_bd_bati)

    image_emprise_mnt_mask = sub_repertory_raster_temp + os.sep + basename_vector_emprise + SUFFIX_MNT + extension_raster
    image_mnt_cut = sub_repertory_raster_temp + os.sep + basename_mnt_input + SUFFIX_CUT + extension_raster
    image_mnt_clean = sub_repertory_raster_temp + os.sep + basename_mnt_input + SUFFIX_CLEAN + extension_raster
    image_mnt_clean_sample = sub_repertory_raster_temp + os.sep + basename_mnt_input + SUFFIX_CLEAN + SUFFIX_SAMPLE + extension_raster
    image_emprise_mns_mask = sub_repertory_raster_temp + os.sep + basename_vector_emprise + SUFFIX_MNS + extension_raster
    image_mns_cut = sub_repertory_raster_temp + os.sep + basename_mns_input + SUFFIX_CUT + extension_raster
    image_mns_clean = sub_repertory_raster_temp + os.sep + basename_mns_input + SUFFIX_CLEAN + extension_raster

    vector_bd_road_temp = sub_repertory_vector_temp + os.sep + basename_mnh + SUFFIX_ROAD + SUFFIX_TMP + extension_vector
    raster_bd_road_mask = sub_repertory_raster_temp + os.sep + basename_mnh + SUFFIX_ROAD + SUFFIX_MASK + extension_raster

    if image_threshold_input != "" :
        basename_threshold_input = os.path.splitext(os.path.basename(image_threshold_input))[0]
        image_threshold_cut = sub_repertory_raster_temp + os.sep + basename_threshold_input + SUFFIX_CUT + extension_raster
        image_threshold_mask = sub_repertory_raster_temp + os.sep + basename_threshold_input + SUFFIX_MASK + extension_raster

    # VERIFICATION SI LE FICHIER DE SORTIE EXISTE DEJA
    # Si un fichier de sortie avec le même nom existe déjà, et si l'option ecrasement est à false, alors on ne fait rien
    check = os.path.isfile(image_mnh_output)
    if check and not overwrite:
        print(bold + yellow +  "createMnh() : " + endC + "Create mnh %s from %s and %s already done : no actualisation" % (image_mnh_output, image_mns_input, image_mnt_input) + endC)
    # Si non, ou si la fonction ecrasement est désative, alors on le calcule
    else:
        if check:
            try: # Suppression de l'éventuel fichier existant
                removeFile(image_mnh_output)
            except Exception:
                pass # Si le fichier ne peut pas être supprimé, on suppose qu'il n'existe pas et on passe à la suite

        # DECOUPAGE DES FICHIERS MS ET MNT D'ENTREE PAR LE FICHIER D'EMPRISE
        if debug >= 3:
            print(bold + green +  "createMnh() : " + endC + "Decoupage selon l'emprise des fichiers %s et %s " %(image_mns_input, image_mnt_input) + endC)

        # Fonction de découpe du mns
        if not cutImageByVector(vector_emprise_input, image_mns_input, image_mns_cut, None, None, False, no_data_value, epsg, format_raster, format_vector) :
            raise NameError (cyan + "createMnh() : " + bold + red + "!!! Une erreur c'est produite au cours du decoupage de l'image : " + image_mns_input + ". Voir message d'erreur." + endC)

        # Fonction de découpe du mnt
        if not cutImageByVector(vector_emprise_input, image_mnt_input, image_mnt_cut, None, None, False, no_data_value, epsg, format_raster, format_vector) :
            raise NameError (cyan + "createMnh() : " + bold + red + "!!! Une erreur c'est produite au cours du decoupage de l'image : " + image_mnt_input + ". Voir message d'erreur." + endC)

        if debug >= 3:
            print(bold + green +  "createMnh() : " + endC + "Decoupage des fichiers %s et %s complet" %(image_mns_cut, image_mnt_cut) + endC)


        # REBOUCHAGE DES TROUS DANS LE MNT D'ENTREE SI NECESSAIRE

        nodata_mnt = getNodataValueImage(image_mnt_cut)
        pixelNodataCount = countPixelsOfValue(image_mnt_cut, nodata_mnt)

        if pixelNodataCount > 0 :

            if debug >= 3:
                print(bold + green +  "createMnh() : " + endC + "Fill the holes MNT for  %s" %(image_mnt_cut) + endC)

            # Rasterisation du vecteur d'emprise pour creer un masque pour boucher les trous du MNT
            rasterizeBinaryVector(vector_emprise_input, image_mnt_cut, image_emprise_mnt_mask, 1, CODAGE_8B)

            # Utilisation de SAGA pour boucher les trous
            fillNodata(image_mnt_cut, image_emprise_mnt_mask, image_mnt_clean, save_results_intermediate)

            if debug >= 3:
                print(bold + green +  "createMnh() : " + endC + "Fill the holes MNT to %s completed" %(image_mnt_clean) + endC)

        else :
            image_mnt_clean = image_mnt_cut
            if debug >= 3:
                print(bold + green +  "\ncreateMnh() : " + endC + "Fill the holes not necessary MNT for %s" %(image_mnt_cut) + endC)

        # REBOUCHAGE DES TROUS DANS LE MNS D'ENTREE SI NECESSAIRE

        nodata_mns = getNodataValueImage(image_mns_cut)
        pixelNodataCount = countPixelsOfValue(image_mns_cut, nodata_mns)

        if pixelNodataCount > 0 :

            if debug >= 3:
                print(bold + green +  "createMnh() : " + endC + "Fill the holes MNS for  %s" %(image_mns_cut) + endC)

            # Rasterisation du vecteur d'emprise pour creer un masque pour boucher les trous du MNS
            rasterizeBinaryVector(vector_emprise_input, image_mns_cut, image_emprise_mns_mask, 1, CODAGE_8B)

            # Utilisation de SAGA pour boucher les trous
            fillNodata(image_mns_cut, image_emprise_mns_mask, image_mns_clean, save_results_intermediate)

            if debug >= 3:
                print(bold + green +  "\ncreateMnh() : " + endC + "Fill the holes MNS to %s completed" %(image_mns_clean) + endC)

        else :
            image_mns_clean = image_mns_cut
            if debug >= 3:
                print(bold + green +  "createMnh() : " + endC + "Fill the holes not necessary MNS for %s" %(image_mns_cut) + endC)

        # CALLER LE FICHIER MNT AU FORMAT DU FICHIER MNS

        # Commande de mise en place de la geométrie re-echantionage
        command = "otbcli_Superimpose -inr " + image_mns_clean + " -inm " + image_mnt_clean + " -mode " + mode_interpolation + " -interpolator " + method_interpolation + " -out " + image_mnt_clean_sample

        if method_interpolation.lower() == 'bco' :
            command += " -interpolator.bco.radius " + str(interpolation_bco_radius)
        if ram_otb > 0:
            command += " -ram %d" %(ram_otb)

        if debug >= 3:
            print(cyan + "createMnh() : " + bold + green + "Réechantillonage du fichier %s par rapport à la reference %s" %(image_mnt_clean, image_mns_clean) + endC)
            print(command)

        exit_code = os.system(command)
        if exit_code != 0:
            print(command)
            raise NameError (cyan + "createMnh() : " + bold + red + "!!! Une erreur c'est produite au cours du superimpose de l'image : " + image_mnt_input + ". Voir message d'erreur." + endC)

        # INCRUSTATION DANS LE MNH DES DONNEES VECTEURS ROUTES

        if debug >= 3:
            print(bold + green +  "createMnh() : " + endC + "Use BD road to clean MNH"  + endC)

        # Creation d'un masque de filtrage des donnes routes (exemple : le NDVI)
        if image_threshold_input != "" :
            if not cutImageByVector(vector_emprise_input, image_threshold_input, image_threshold_cut, None, None, False, no_data_value, epsg, format_raster, format_vector) :
                raise NameError (cyan + "createMnh() : " + bold + red + "!!! Une erreur c'est produite au cours du decoupage de l'image : " + image_threshold_input + ". Voir message d'erreur." + endC)
            createBinaryMask(image_threshold_cut, image_threshold_mask, threshold_bd_value, False, CODAGE_8B)

        # Execution de la fonction createMacroSamples pour une image correspondant au données routes
        if bd_road_vector_input_list != [] :
            createMacroSamples(image_mns_clean, vector_emprise_input, vector_bd_road_temp, raster_bd_road_mask, bd_road_vector_input_list, bd_road_buff_list, sql_road_expression_list, path_time_log, basename_mnh, simplify_vector_param, format_vector, extension_vector, save_results_intermediate, overwrite)

        if debug >= 3:
            print(bold + green +  "\ncreateMnh() : " + endC + "File raster from BD road is create %s" %(raster_bd_road_mask) + endC)

        # CALCUL DU MNH

        # Calcul par bandMath du MNH definir l'expression qui soustrait le MNT au MNS en introduisant le biais et en mettant les valeurs à 0 à une valeur approcher de 0.0000001
        delta = ""
        if height_bias > 0 :
            delta = "+%s" %(str(height_bias))
        elif height_bias < 0 :
            delta = "-%s" %(str(abs(height_bias)))
        else :
            delta = ""

        # Definition de l'expression
        if bd_road_vector_input_list != [] :
            if image_threshold_input != "" :
                expression = "\"im3b1 > 0 and im4b1 > 0?%s:(im1b1-im2b1%s) > 0.0?im1b1-im2b1%s:%s\"" %(str(PRECISION), delta, delta, str(PRECISION))
                command = "otbcli_BandMath -il %s %s %s %s -out %s %s -exp %s" %(image_mns_clean, image_mnt_clean_sample, raster_bd_road_mask, image_threshold_mask, image_mnh_tmp, CODAGE_F, expression)
            else :
                expression = "\"im3b1 > 0?%s:(im1b1-im2b1%s) > 0.0?im1b1-im2b1%s:%s\"" %(str(PRECISION), delta, delta, str(PRECISION))
                command = "otbcli_BandMath -il %s %s %s -out %s %s -exp %s" %(image_mns_clean, image_mnt_clean_sample, raster_bd_road_mask, image_mnh_tmp, CODAGE_F, expression)
        else :
            expression = "\"(im1b1-im2b1%s) > 0.0?im1b1-im2b1%s:%s\"" %(delta, delta, str(PRECISION))
            command = "otbcli_BandMath -il %s %s -out %s %s -exp %s" %(image_mns_clean, image_mnt_clean_sample, image_mnh_tmp, CODAGE_F, expression)

        if ram_otb > 0:
            command += " -ram %d" %(ram_otb)

        if debug >= 3:
            print(cyan + "createMnh() : " + bold + green + "Calcul du MNH  %s difference du MNS : %s par le MNT :%s" %(image_mnh_tmp, image_mns_clean, image_mnt_clean_sample) + endC)
            print(command)

        exitCode = os.system(command)
        if exitCode != 0:
            print(command)
            raise NameError(cyan + "createMnh() : " + bold + red + "An error occured during otbcli_BandMath command to compute MNH " + image_mnh_tmp + ". See error message above." + endC)

        # DECOUPAGE DU MNH

        if bd_build_vector_input_list == []:
            image_mnh_road = image_mnh_output

        if debug >= 3:
            print(bold + green +  "createMnh() : " + endC + "Decoupage selon l'emprise du fichier mnh %s " %(image_mnh_tmp) + endC)

        # Fonction de découpe du mnh
        if not cutImageByVector(vector_emprise_input, image_mnh_tmp, image_mnh_road, None, None, False, no_data_value, epsg, format_raster, format_vector) :
            raise NameError (cyan + "createMnh() : " + bold + red + "!!! Une erreur c'est produite au cours du decoupage de l'image : " + image_mns_input + ". Voir message d'erreur." + endC)

        if debug >= 3:
            print(bold + green +  "createMnh() : " + endC + "Decoupage du fichier mnh %s complet" %(image_mnh_road) + endC)

        # INCRUSTATION DANS LE MNH DES DONNEES VECTEURS BATIS

        # Si demander => liste de fichier vecteur bati passé en donnée d'entrée
        if bd_build_vector_input_list != []:

            # Découpage des vecteurs de bd bati exogenes avec l'emprise
            vectors_build_cut_list = []
            for vector_build_input in bd_build_vector_input_list :
                vector_name = os.path.splitext(os.path.basename(vector_build_input))[0]
                vector_build_cut = sub_repertory_vector_temp + os.sep + vector_name + SUFFIX_CUT + extension_vector
                vectors_build_cut_list.append(vector_build_cut)
            cutoutVectors(vector_emprise_input, bd_build_vector_input_list, vectors_build_cut_list, format_vector)

            # Fusion des vecteurs batis découpés
            fusionVectors (vectors_build_cut_list, vector_bd_bati_temp)

            # Croisement vecteur rasteur entre le vecteur fusion des batis et le MNH créé precedement
            statisticsVectorRaster(image_mnh_road, vector_bd_bati_temp, "", 1, False, False, True, ['PREC_PLANI','PREC_ALTI','ORIGIN_BAT','median','sum','std','unique','range'], [], {}, True, no_data_value, format_vector, path_time_log, save_results_intermediate, overwrite)

            # Calcul de la colonne delta_H entre les hauteurs des batis et la hauteur moyenne du MNH sous le bati
            COLUMN_ID = "ID"
            COLUMN_H_BUILD = "HAUTEUR"
            COLUMN_H_BUILD_MIN = "Z_MIN"
            COLUMN_H_BUILD_MAX = "Z_MAX"
            COLUMN_H_MNH = "mean"
            COLUMN_H_MNH_MIN = "min"
            COLUMN_H_MNH_MAX = "max"
            COLUMN_H_DIFF = "H_diff"

            field_type = ogr.OFTReal
            field_value = 0.0
            field_width = 20
            field_precision = 2
            attribute_name_dico = {}
            attribute_name_dico[COLUMN_ID] = ogr.OFTString
            attribute_name_dico[COLUMN_H_BUILD] = ogr.OFTReal
            attribute_name_dico[COLUMN_H_MNH] = ogr.OFTReal

            # Ajouter la nouvelle colonne H_diff
            addNewFieldVector(vector_bd_bati_temp, COLUMN_H_DIFF, field_type, field_value, field_width, field_precision, format_vector)

            # Recuperer les valeur de hauteur du bati et du mnt dans le vecteur
            data_z_dico = getAttributeValues(vector_bd_bati_temp, None, None, attribute_name_dico, format_vector)

            # Calculer la difference des Hauteur bati et mnt
            field_new_values_dico = {}
            for index in range(len(data_z_dico[COLUMN_ID])) :
                index_polygon = data_z_dico[COLUMN_ID][index]
                delta_h = abs(data_z_dico[COLUMN_H_BUILD][index] - data_z_dico[COLUMN_H_MNH][index])
                field_new_values_dico[index_polygon] = {COLUMN_H_DIFF:delta_h}

            # Mettre à jour la colonne H_diff dans le vecteur
            setAttributeIndexValuesList(vector_bd_bati_temp, COLUMN_ID, field_new_values_dico, format_vector)

            # Suppression de tous les polygones bati dons la valeur du delat H est inferieur à threshold_delta_h
            column = "'%s, %s, %s, %s, %s, %s, %s, %s'"% (COLUMN_ID, COLUMN_H_BUILD, COLUMN_H_BUILD_MIN, COLUMN_H_BUILD_MAX, COLUMN_H_MNH, COLUMN_H_MNH_MIN, COLUMN_H_MNH_MAX, COLUMN_H_DIFF)
            expression = "%s > %s" % (COLUMN_H_DIFF, threshold_delta_h)
            filterSelectDataVector(vector_bd_bati_temp, vector_bd_bati, column, expression, overwrite, format_vector)

            # Attention!!!! PAUSE pour trie et verification des polygones bati nom deja present dans le MNH ou non
            if not automatic :
                print(bold + blue +  "Application MnhCreation => " + endC + "Vérification manuelle du vecteur bati %s pour ne concerver que les batis non présent dans le MNH courant %s" %(vector_bd_bati_temp, image_mnh_road) + endC)
                input(bold + yellow + "Appuyez sur entree pour continuer le programme..." + endC)

            # Creation du masque bati avec pour H la hauteur des batiments
            rasterizeVector(vector_bd_bati, raster_bd_bati, image_mnh_road, COLUMN_H_BUILD, codage=CODAGE_F)

            # Fusion du mask des batis et du MNH temporaire
            expression = "\"im1b1 > 0.0?im1b1:im2b1\""
            command = "otbcli_BandMath -il %s %s -out %s %s -exp %s" %(raster_bd_bati, image_mnh_road, image_mnh_output, CODAGE_F, expression)

            if ram_otb > 0:
                command += " -ram %d" %(ram_otb)

            if debug >= 3:
                print(cyan + "createMnh() : " + bold + green + "Amelioration du MNH  %s ajout des hauteurs des batis %s" %(image_mnh_road, raster_bd_bati) + endC)
                print(command)

            exitCode = os.system(command)
            if exitCode != 0:
                print(command)
                raise NameError(cyan + "createMnh() : " + bold + red + "An error occured during otbcli_BandMath command to compute MNH Final " + image_mnh_output + ". See error message above." + endC)

    # SUPPRESIONS FICHIERS INTERMEDIAIRES INUTILES

    # Suppression des fichiers intermédiaires
    if not save_results_intermediate :
        if bd_build_vector_input_list != []:
            removeFile(image_mnh_road)
        if image_threshold_input != "" :
            removeFile(image_threshold_cut)
            removeFile(image_threshold_mask)
        removeFile(raster_bd_bati)
        removeVectorFile(vector_bd_road_temp)
        removeVectorFile(vector_bd_bati_temp)
        removeVectorFile(vector_bd_bati) # A confirmer!!!
        removeFile(raster_bd_road_mask)
        removeFile(image_mnh_tmp)
        deleteDir(sub_repertory_raster_temp)
        deleteDir(sub_repertory_vector_temp)

    print(endC)
    print(bold + green + "## END : MNH CREATION" + endC)
    print(endC)

    # Mise à jour du Log
    ending_event = "createMnh() : MNH creation ending : "
    timeLine(path_time_log,ending_event)

    return

########################################################################
# FONCTION createMnhFromMnsCorrel()                                    #
########################################################################
def createMnhFromMnsCorrel(vector_emprise_input, image_mnh_output, image_reference_input, rep_mnt_input="/mnt/Geomatique/REF_DTER_OCC/IGN/RGE_ALTI/RGE_ALTI_1M", rep_mns_input="/mnt/Geomatique/REF_DTER_OCC/IGN/MNS_Correl", year=2026, zone="FXX", keep_mnt_mns=True, nb_cpus=30, path_time_log="", save_results_intermediate=False, overwrite=True):
    """
    # ROLE :
    #     Créer un MNH à partir de données MNS Correl et RGE ALTI 1M
    #
    # ENTREES DE LA FONCTION :
    #     vector_emprise_input : fichier d'emprise de la zone d'étude (entrée vecteur)
    #     image_mnh_output : fichier MNH (sortie raster)
    #     image_reference_input : fichier de référence pour générer le MNH (entrée raster)
    #     rep_mnt_input : répertoire où sont stockées les archives MNT du RGE ALTI 1M. Par défaut, /mnt/Geomatique/REF_DTER_OCC/IGN/RGE_ALTI/RGE_ALTI_1M
    #     rep_mns_input : répertoire où sont stockées les archives MNS du MNS Correl. Par défaut, /mnt/Geomatique/REF_DTER_OCC/IGN/MNS_Correl
    #     year : millésime (ou plus proche millésime) des données MNT/MNS à utiliser. Par défaut, 2026
    #     zone : définition du territoire d'étude. Par défaut, FXX
    #     keep_mnt_mns : choix de garder les MNT et MNS à la fin du traitement. Par défaut, True
    #     nb_cpus : nombre de CPUs à utiliser pour lancer l'exécution en parallèle (les threads, ou tâches, seront alors équitablement répartis sur la ressource).
    #     path_time_log : fichier log de sortie, par défaut vide
    #     save_results_intermediate : fichiers temporaires conservés, par défaut = False
    #     overwrite : écrase si un fichier existant a le même nom qu'un fichier de sortie, par défaut = True
    #
    # SORTIES DE LA FONCTION :
    #     N.A.
    """
    if debug >= 3:
        print(bold + green + "Créer un MNH à partir de données MNS Correl et RGE ALTI 1M - Variables dans la fonction :" + endC)
        print(cyan + "createMnhFromMnsCorrel() : " + endC + "vector_emprise_input : " + str(vector_emprise_input) + endC)
        print(cyan + "createMnhFromMnsCorrel() : " + endC + "image_mnh_output : " + str(image_mnh_output) + endC)
        print(cyan + "createMnhFromMnsCorrel() : " + endC + "image_reference_input : " + str(image_reference_input) + endC)
        print(cyan + "createMnhFromMnsCorrel() : " + endC + "rep_mnt_input : " + str(rep_mnt_input) + endC)
        print(cyan + "createMnhFromMnsCorrel() : " + endC + "rep_mns_input : " + str(rep_mns_input) + endC)
        print(cyan + "createMnhFromMnsCorrel() : " + endC + "year : " + str(year) + endC)
        print(cyan + "createMnhFromMnsCorrel() : " + endC + "zone : " + str(zone) + endC)
        print(cyan + "createMnhFromMnsCorrel() : " + endC + "keep_mnt_mns : " + str(keep_mnt_mns) + endC)
        print(cyan + "createMnhFromMnsCorrel() : " + endC + "nb_cpus : " + str(nb_cpus) + endC)
        print(cyan + "createMnhFromMnsCorrel() : " + endC + "path_time_log : " + str(path_time_log) + endC)
        print(cyan + "createMnhFromMnsCorrel() : " + endC + "save_results_intermediate : " + str(save_results_intermediate) + endC)
        print(cyan + "createMnhFromMnsCorrel() : " + endC + "overwrite : " + str(overwrite) + endC)

    # Définition des constantes
    MNT_LENGTH_STRUCTURE, MNT_SEARCH_STRUCTURE_1, MNT_SEARCH_STRUCTURE_2, MNT_SEARCH_STRUCTURE_3, MNT_SPLIT_STRUCTURE = 5, "RGEALTI", "1_DONNEES_LIVRAISON_", "RGEALTI_MNT_", "_"
    MNS_LENGTH_STRUCTURE, MNS_SEARCH_STRUCTURE_1, MNS_SEARCH_STRUCTURE_2, MNS_SEARCH_STRUCTURE_3, MNS_SPLIT_STRUCTURE = 5, "MNS-Correl", "1_DONNEES_LIVRAISON_", "MNS-C_", "-"
    MNS_ARCHIVE_STRUCTURE_FILE, MNS_WRONG_TILE_NAME, MNS_WRONG_TILE_VALUE = "000_Documentation/structure_archives_MNS.csv", "xxx0", "ymin"
    TILE_SIZE = 1000

    # Nombre de cpus disponibles
    #num_cpus = os.cpu_count()
    num_cpus = getNumberCPU()
    # Si le nombre de CPUs demandé dépasse le nombre de cpus disponibles, il est revu à la baisse et un warning est affiché
    if nb_cpus > num_cpus:
        if debug >= 1:
            print(cyan + "createMnhFromMnsCorrel() : " + bold + yellow + f"Le nombre de threads demandés ({nb_cpus}) est supérieur au nombre de CPUs disponibles ({num_cpus}). Il sera donc réduit." + endC)
        nb_cpus = num_cpus
    # Obtenir la liste de tous les CPUs disponibles
    available_cpus = list(range(psutil.cpu_count(logical=True)))
    # Sélectionner les n premiers CPUs
    selected_cpus = available_cpus[:nb_cpus]
    # Appliquer l'affinité au processus actuel
    p = psutil.Process(os.getpid())
    p.cpu_affinity(selected_cpus)
    if debug >= 2:
        print(cyan + "createMnhFromMnsCorrel() : " + bold + green + "DEBUT DES TRAITEMENTS" + endC)

    # Mise à jour du log
    starting_event = "createMnhFromMnsCorrel() : Début du traitement : "
    timeLine(path_time_log, starting_event)

    # Gestion des variables de sortie
    output_directory = os.path.dirname(image_mnh_output)
    output_MNH_basename = os.path.basename(os.path.splitext(image_mnh_output)[0])
    output_MNH_extension = os.path.splitext(image_mnh_output)[1]
    output_MNT_raster = output_directory + os.sep + output_MNH_basename + "_-_MNT_RGE_ALTI_1M" + output_MNH_extension
    output_MNS_raster = output_directory + os.sep + output_MNH_basename + "_-_MNS_MNS_Correl" + output_MNH_extension

    # Gestion des variables temporaires
    temp_directory = output_directory + os.sep + output_MNH_basename + "_MnhCreation_temp"
    temp_MNT_directory = temp_directory + os.sep + "RGE_ALTI_1M"
    MNT_to_vrt_files = temp_directory + os.sep + "RGE_ALTI_1M_files.txt"
    MNT_vrt = temp_directory + os.sep + "RGE_ALTI_1M.vrt"
    temp_MNS_directory = temp_directory + os.sep + "MNS_Correl"
    MNS_to_vrt_files = temp_directory + os.sep + "MNS_Correl_files.txt"
    MNS_vrt = temp_directory + os.sep + "MNS_Correl.vrt"

    # Nettoyage des traitements précédents
    if overwrite:
        if debug >= 3:
            print(cyan + "createMnhFromMnsCorrel() : " + endC + "Nettoyage des traitements précédents." + endC)

        removeFile(image_mnh_output)
        removeFile(output_MNT_raster)
        removeFile(output_MNS_raster)
        cleanTempData(temp_directory)

    else:
        if os.path.exists(image_mnh_output):
            print(cyan + "createMnhFromMnsCorrel() : " + bold + yellow + "Le fichier de sortie existe déjà et ne sera pas regénéré." + endC)
            exit(0)
        pass

    if not os.path.exists(temp_MNT_directory):
        os.makedirs(temp_MNT_directory)
    if not os.path.exists(temp_MNS_directory):
        os.makedirs(temp_MNS_directory)

    ####################################################################

    ###########
    # Etape 0 # Préparation des traitements
    ###########

    # Test existence du fichier vecteur d'emprise
    if not os.path.isfile(vector_emprise_input):
        raise NameError(cyan + "createMnhFromMnsCorrel() : " + bold + red + f"Error: Input vector file {vector_emprise_input} not exists!" + endC)

    # Gestion des variables du fichier vecteur d'emprise
    format_vector_list = [ogr.GetDriver(i).GetDescription() for i in range(ogr.GetDriverCount())]
    i = 0
    for input_format_vector in format_vector_list:
        driver = ogr.GetDriverByName(input_format_vector)
        data_source_input = driver.Open(vector_emprise_input, 0)
        if data_source_input is not None:
            data_source_input.Destroy()
            break
        i += 1
    input_format_vector = format_vector_list[i]
    input_epsg_vector, input_projection_vector = getProjection(vector_emprise_input, format_vector = input_format_vector)
    geometry_list = getGeomPolygons(vector_emprise_input, col=None, value=None, format_vector=input_format_vector)
    geometry_ROI = geometry_list[0]

    # Test existence du fichier raster de référence
    if not os.path.isfile(image_reference_input):
        raise NameError(cyan + "createMnhFromMnsCorrel() : " + bold + red + f"Error: Input raster file {image_reference_input} not exists!" + endC)

    # Gestion des variables du fichier raster de référence
    xmin_img, xmax_img, ymin_img, ymax_img = getEmpriseImage(image_reference_input)
    pixel_width, pixel_height = getPixelWidthXYImage(image_reference_input)

    # Test existence du répertoire MNT d'entrée
    if not os.path.isdir(rep_mnt_input):
        raise NameError(cyan + "createMnhFromMnsCorrel() : " + bold + red + f"Error: Input MNT directory {rep_mnt_input} is empty!" + endC)

    # Gestion des archives MNT
    MNT_zip_files_list = [input_file for input_file in glob.glob(rep_mnt_input + os.sep + "D*/*/*.7z")]
    MNT_zip_files_list += [input_file for input_file in glob.glob(rep_mnt_input + os.sep + "D*/*/*.7z.001")]
    MNT_zip_files_list.sort()

    # Test existence du répertoire MNS d'entrée
    if not os.path.isdir(rep_mns_input):
        raise NameError(cyan + "createMnhFromMnsCorrel() : " + bold + red + f"Error: Input MNS directory {rep_mns_input} is empty!" + endC)

    # Gestion des archives MNS
    MNS_zip_files_list = [input_file for input_file in glob.glob(rep_mns_input + os.sep + "D*/*/*.7z")]
    MNS_zip_files_list += [input_file for input_file in glob.glob(rep_mns_input + os.sep + "D*/*/*.7z.001")]
    MNS_zip_files_list.sort()

    # Test existence du fichier de structure des archives/dalles MNS
    input_MNS_structure_file = rep_mns_input + os.sep + MNS_ARCHIVE_STRUCTURE_FILE
    if not os.path.isfile(input_MNS_structure_file):
        raise NameError(cyan + "createMnhFromMnsCorrel() : " + bold + red + f"Error: MNS archive/tile structure file {input_MNS_structure_file} not exists!" + endC)
    MNS_tile_structure = readTextFileBySeparator(input_MNS_structure_file, ";")

    # Gestion des départements
    if zone == "FXX":
        epsg, classe, code = 2154, "departement", "INSEE_DEP"
    elif zone == "GLP":
        epsg, classe, code = 5490, "departement", "INSEE_DEP"
    elif zone == "MTQ":
        epsg, classe, code = 5490, "departement", "INSEE_DEP"
    elif zone == "GUF":
        epsg, classe, code = 2972, "departement", "INSEE_DEP"
    elif zone == "REU":
        epsg, classe, code = 2975, "departement", "INSEE_DEP"
    elif zone == "MYT":
        epsg, classe, code = 4471, "departement", "INSEE_DEP"
    elif zone == "SPM":
        epsg, classe, code = 4467, "collectivite_territoriale", "INSEE_COL"
    elif zone == "BLM":
        epsg, classe, code = 5490, "collectivite_territoriale", "INSEE_COL"
    elif zone == "MAF":
        epsg, classe, code = 5490, "collectivite_territoriale", "INSEE_COL"
    else:
        raise NameError(cyan + "createMnhFromMnsCorrel() : " + bold + red + f"Error: Zone {zone} is not in the available zones (FXX, GLP, MTQ, GUF, REU, MYT, SPM, BLM, MAF)!" + endC)
    if input_epsg_vector != epsg:
        raise NameError(cyan + "createMnhFromMnsCorrel() : " + bold + red + f"Error: Input vector EPSG ({input_epsg_vector}) is not the same as reference EPSG ({epsg}) for this zone ({zone})!" + endC)

    #############
    # Etape 1/4 # Gestion des dalles 1 km des départements intersectant la zone d'étude
    #############

    if (not os.path.exists(output_MNT_raster) or not os.path.exists(output_MNS_raster)) and (not os.path.exists(MNT_vrt) or not os.path.exists(MNS_vrt)):
        if debug >= 2:
            print(cyan + "createMnhFromMnsCorrel() : " + bold + green + "ETAPE 1/4 - Début de la gestion des dalles 1 km des départements intersectant la zone d'étude." + endC)

        # Gestion des départements
        dpts_dico = {}
        BD_TOPO_emprise = temp_directory + os.sep + "ADMINISTRATIF" + os.sep + classe.upper() + ".shp"
        year_BD_TOPO = 2020 if year < 2020 else 2025 if year > 2025 else year
        os.system(f"python -m ExportBdTopoFromPostgres -in {vector_emprise_input} -out {temp_directory} -buf -1 -year {year_BD_TOPO} -zone {zone} -classes {classe} -vef 'ESRI Shapefile' -vee .shp -debug 0")
        datasource = ogr.Open(BD_TOPO_emprise)
        layer = datasource.GetLayer()
        for feature in layer:
            dpt = "D" + str(feature.GetField(code)).zfill(3)
            envelope = feature.GetGeometryRef().GetEnvelope()
            dpts_dico[dpt] = envelope
        datasource.Destroy()

        # Gestion des dalles
        tiles_dpt_ROI_dico = {}
        for dpt, envelope in dpts_dico.items():
            xmin_dpt, xmax_dpt, ymin_dpt, ymax_dpt = math.floor(envelope[0]/TILE_SIZE), math.ceil(envelope[1]/TILE_SIZE), math.floor(envelope[2]/TILE_SIZE), math.ceil(envelope[3]/TILE_SIZE)
            tiles_list = []
            for x in range(xmin_dpt, xmax_dpt, 1):
                for y in range(ymin_dpt, ymax_dpt, 1):
                    xmin_tile, xmax_tile, ymin_tile, ymax_tile = x*TILE_SIZE, (x+1)*TILE_SIZE, y*TILE_SIZE, (y+1)*TILE_SIZE
                    geometry_tile = ogr.CreateGeometryFromWkt(f"POLYGON (({xmin_tile} {ymax_tile}, {xmax_tile} {ymax_tile}, {xmax_tile} {ymin_tile}, {xmin_tile} {ymin_tile}, {xmin_tile} {ymax_tile}))")
                    intersect_tile_ROI = geometry_tile.Intersects(geometry_ROI)
                    if intersect_tile_ROI:
                        tiles_list.append([int(xmin_tile/TILE_SIZE), int(xmax_tile/TILE_SIZE), int(ymin_tile/TILE_SIZE), int(ymax_tile/TILE_SIZE)])
            tiles_dpt_ROI_dico[dpt] = tiles_list
        if debug >= 2:
            print(cyan + "createMnhFromMnsCorrel() : " + bold + green + "ETAPE 1/4 - Fin de la gestion des dalles 1 km des départements intersectant la zone d'étude." + endC)

    #############
    # Etape 2/4 # Création du MNT à partir des données RGE ALTI 1M
    #############

    def MNT_creation():
        if not os.path.exists(output_MNT_raster):
            if debug >= 2:
                print(cyan + "createMnhFromMnsCorrel() : " + bold + green + "ETAPE 2/4 - Début de la création du MNT à partir des données RGE ALTI 1M." + endC)

            if not os.path.exists(MNT_vrt):

                for dpt, tiles_list in tiles_dpt_ROI_dico.items():

                    # Gestion de l'archive
                    MNT_zip_files_list_selection = [zip_file for zip_file in MNT_zip_files_list if dpt in zip_file]
                    if len(MNT_zip_files_list_selection) == 0:
                        raise NameError(cyan + "createMnhFromMnsCorrel() : " + bold + red + f"Error: There are no MNT archive to treat for the department {dpt}!")
                    elif len(MNT_zip_files_list_selection) == 1:
                        MNT_zip_file = MNT_zip_files_list_selection[0]
                    else:
                        MNT_date_list = [datetime.datetime(int(MNT_zip_file.split(os.sep)[-2:-1][0].split("-")[0]), int(MNT_zip_file.split(os.sep)[-2:-1][0].split("-")[1]), int(MNT_zip_file.split(os.sep)[-2:-1][0].split("-")[2])) for MNT_zip_file in MNT_zip_files_list_selection]
                        MNT_date_to_keep = min(MNT_date_list, key = lambda i: abs(i - datetime.datetime(year, 6, 1))).strftime("%Y-%m-%d")
                        MNT_zip_file = [zip_file for zip_file in MNT_zip_files_list_selection if MNT_date_to_keep in zip_file][0]
                    MNT_zip_file_structure = read7zArchiveStructure(MNT_zip_file)
                    for zip_file_structure in MNT_zip_file_structure:
                        zip_file_structure_split = zip_file_structure.split(os.sep)
                        if len(zip_file_structure_split) == MNT_LENGTH_STRUCTURE and MNT_SEARCH_STRUCTURE_1 in zip_file_structure_split[1] and MNT_SEARCH_STRUCTURE_2 in zip_file_structure_split[2] and MNT_SEARCH_STRUCTURE_3 in zip_file_structure_split[3]:
                            MNT_structure = zip_file_structure
                            break
                    MNT_dir_structure = MNT_structure.split(os.sep)
                    MNT_file_structure = MNT_dir_structure[4].split(MNT_SPLIT_STRUCTURE)

                    # Initialisation de la liste pour le multi-threading
                    thread_tiles_list = []
                    # Export des dalles
                    for tile in tiles_list:
                        xmin_tile, xmax_tile, ymin_tile, ymax_tile = tile[0], tile[1], tile[2], tile[3]
                        MNT_tile = str(xmin_tile).zfill(4) + MNT_SPLIT_STRUCTURE + str(ymax_tile).zfill(4)
                        MNT_tile_directory = MNT_dir_structure[0] + os.sep + MNT_dir_structure[1] + os.sep + MNT_dir_structure[2] + os.sep + MNT_dir_structure[3]
                        MNT_tile_basename = MNT_file_structure[0] + MNT_SPLIT_STRUCTURE + MNT_file_structure[1] + MNT_SPLIT_STRUCTURE + MNT_tile + MNT_SPLIT_STRUCTURE + MNT_file_structure[4] + MNT_SPLIT_STRUCTURE + MNT_file_structure[5] + MNT_SPLIT_STRUCTURE + MNT_file_structure[6]
                        MNT_tile_file = MNT_tile_directory + os.sep + MNT_tile_basename
                        MNT_new_file = temp_MNT_directory + os.sep + MNT_tile_basename
                        if not os.path.exists(MNT_new_file):
                            command = f"7z e -aos {MNT_zip_file} -o{temp_MNT_directory} {MNT_tile_file} > /tmp/tmp"
                            if debug >= 4:
                                command = f"7z e -aos {MNT_zip_file} -o{temp_MNT_directory} {MNT_tile_file}"
                            # Execution par multi-threading
                            thread = SubprocessThread(command)
                            thread.start()
                            thread_tiles_list.append(thread)

                    # Attente fin de tout les threads
                    try:
                        for thread in thread_tiles_list:
                            thread.join()
                            if thread.stdout:
                                if debug >= 3:
                                    print(f"\nSortie du thread {thread.command}:\n{thread.stdout}\n\n")
                    except:
                        print(thread.stderr)
                        raise NameError(cyan + "createMnhFromMnsCorrel() : " + bold + red + "Erreur d'exécution : impossible de demarrer le thread" + endC)

                # Création du raster virtuel
                vrt_files_list = ""
                for input_MNT in glob.glob(temp_MNT_directory + os.sep + "*"):
                    vrt_files_list += input_MNT + "\n"
                writeTextFile(MNT_to_vrt_files, vrt_files_list)
                command = f"gdalbuildvrt -a_srs EPSG:{epsg} -input_file_list {MNT_to_vrt_files} {MNT_vrt}"
                exitCode = os.system(command)
                if exitCode != 0:
                   print(command)
                   raise NameError(cyan + "createMnhFromMnsCorrel() : " + bold + red + "An error occured during gdalbuildvrt command to compute MNH Final " + image_mnh_output + ". See error message above." + endC)

            # Découpage du MNT
            command = f"gdalwarp -wo NUM_THREADS={nb_cpus} -te {xmin_img} {ymin_img} {xmax_img} {ymax_img} -tr {pixel_width} {pixel_height} -tap -cutline {vector_emprise_input} {MNT_vrt} {output_MNT_raster}"
            exitCode = os.system(command)
            if exitCode != 0:
                print(command)
                raise NameError(cyan + "createMnhFromMnsCorrel() : " + bold + red + "An error occured during otbcli_BandMath command to compute MNH Final " + image_mnh_output + ". See error message above." + endC)

            if debug >= 2:
                print(cyan + "createMnhFromMnsCorrel() : " + bold + green + "ETAPE 2/4 - Fin de la création du MNT à partir des données RGE ALTI 1M." + endC)

    thread_MNT = threading.Thread(target=MNT_creation)
    thread_MNT.start()
    thread_MNT.join()

    #############
    # Etape 3/4 # Création du MNS à partir des données MNS Correl
    #############

    def MNS_creation():
        if not os.path.exists(output_MNS_raster):
            if debug >= 2:
                print(cyan + "createMnhFromMnsCorrel() : " + bold + green + "ETAPE 3/4 - Début de la création du MNS à partir des données MNS Correl." + endC)

            if not os.path.exists(MNS_vrt):

                for dpt, tiles_list in tiles_dpt_ROI_dico.items():
                    # Gestion de l'archive
                    MNS_tile_structure_selection = [structure for structure in MNS_tile_structure if dpt in structure]
                    MNS_zip_files_list_selection = [zip_file for zip_file in MNS_zip_files_list if dpt in zip_file]
                    if len(MNS_zip_files_list_selection) == 0:
                        raise NameError(cyan + "createMnhFromMnsCorrel() : " + bold + red + f"Error: There are no MNS archive to treat for the department {dpt}!")
                    elif len(MNS_zip_files_list_selection) == 1:
                        MNS_zip_file = MNS_zip_files_list_selection[0]
                        MNS_year = os.path.dirname(MNS_zip_file).split(os.sep)[-1]
                    else:
                        MNS_years_list = [int(MNS_zip_file.split(os.sep)[-2:-1][0]) for MNS_zip_file in MNS_zip_files_list_selection]
                        MNS_year = str(MNS_years_list[min(range(len(MNS_years_list)), key = lambda i: abs(MNS_years_list[i] - year))])
                        if str(year-1) in str(MNS_years_list) and str(year+1) in str(MNS_years_list):
                            MNS_year = str(year+1)
                        MNS_zip_file = [zip_file for zip_file in MNS_zip_files_list_selection if MNS_year in zip_file][0]
                    MNS_tile_structure_selected = [structure for structure in MNS_tile_structure_selection if MNS_year in structure][0]
                    MNS_zip_file_structure = read7zArchiveStructure(MNS_zip_file)
                    for zip_file_structure in MNS_zip_file_structure:
                        zip_file_structure_split = zip_file_structure.split(os.sep)
                        if len(zip_file_structure_split) == MNS_LENGTH_STRUCTURE and MNS_SEARCH_STRUCTURE_1 in zip_file_structure_split[1] and MNS_SEARCH_STRUCTURE_2 in zip_file_structure_split[2] and MNS_SEARCH_STRUCTURE_3 in zip_file_structure_split[3]:
                            MNS_structure = zip_file_structure
                            break
                    MNS_dir_structure = MNS_structure.split(os.sep)
                    MNS_file_structure = MNS_dir_structure[4].split(MNS_SPLIT_STRUCTURE)

                    # Initialisation de la liste pour le multi-threading
                    thread_tiles_list = []
                    # Export des dalles
                    for tile in tiles_list:
                        xmin_tile, xmax_tile, ymin_tile, ymax_tile = tile[0], tile[1], tile[2], tile[3]
                        x_tile = str(xmin_tile).ljust(4, '0') if MNS_tile_structure_selected[2] == MNS_WRONG_TILE_NAME else str(xmin_tile).zfill(4)
                        y_tile = str(ymax_tile-1) if MNS_tile_structure_selected[5] == MNS_WRONG_TILE_VALUE else str(ymax_tile)
                        MNS_tile = x_tile + MNS_SPLIT_STRUCTURE + y_tile
                        MNS_tile_directory = MNS_dir_structure[0] + os.sep + MNS_dir_structure[1] + os.sep + MNS_dir_structure[2] + os.sep + MNS_dir_structure[3]
                        MNS_tile_basename = MNS_file_structure[0] + MNS_SPLIT_STRUCTURE + MNS_file_structure[1] + MNS_SPLIT_STRUCTURE + MNS_tile + MNS_SPLIT_STRUCTURE + MNS_file_structure[4] + MNS_SPLIT_STRUCTURE + MNS_file_structure[5]
                        MNS_tile_file = MNS_tile_directory + os.sep + MNS_tile_basename
                        MNS_new_file = temp_MNS_directory + os.sep + MNS_tile_basename
                        if not os.path.exists(MNS_new_file):
                            command = f"7z e -aos {MNS_zip_file} -o{temp_MNS_directory} {MNS_tile_file} > /tmp/tmp"
                            if debug >= 4:
                                command = f"7z e -aos {MNS_zip_file} -o{temp_MNS_directory} {MNS_tile_file}"
                            # execution par multi-threading
                            thread = SubprocessThread(command)
                            thread.start()
                            thread_tiles_list.append(thread)

                    try:
                        # Attente fin de tout les threads
                        for thread in thread_tiles_list:
                            thread.join()
                            if thread.stdout:
                                if debug >= 3:
                                    print(f"\nSortie du thread {thread.command}:\n{thread.stdout}\n\n")
                    except:
                        print(thread.stderr)
                        raise NameError(cyan + "createMnhFromMnsCorrel() : " + bold + red + "Erreur d'exécution : impossible de demarrer le thread" + endC)

                # Création du raster virtuel
                vrt_files_list = ""
                for input_MNS in glob.glob(temp_MNS_directory + os.sep + "*"):
                    vrt_files_list += input_MNS + "\n"
                writeTextFile(MNS_to_vrt_files, vrt_files_list)
                command = f"gdalbuildvrt -input_file_list {MNS_to_vrt_files} {MNS_vrt}"
                exitCode = os.system(command)
                if exitCode != 0:
                   print(command)
                   raise NameError(cyan + "createMnhFromMnsCorrel() : " + bold + red + "An error occured during gdalbuildvrt command to compute MNH Final " + image_mnh_output + ". See error message above." + endC)
                # Traitement des cas particulier des MNS Outre-Mer mal projetés
                epsg_vrt, srs_vrt = getProjectionImage(MNS_vrt)
                if epsg_vrt != epsg:
                    command = f"gdal_edit.py -a_srs EPSG:{epsg} {MNS_vrt}"
                    exitCode = os.system(command)
                    if exitCode != 0:
                        print(command)
                        raise NameError(cyan + "createMnhFromMnsCorrel() : " + bold + red + "An error occured during gdal_edit command to compute MNH Final " + image_mnh_output + ". See error message above." + endC)

            # Découpage du MNS
            command = f"gdalwarp -wo NUM_THREADS={nb_cpus} -te {xmin_img} {ymin_img} {xmax_img} {ymax_img} -tr {pixel_width} {pixel_height} -tap -dstnodata 0 -cutline {vector_emprise_input} {MNS_vrt} {output_MNS_raster}"
            exitCode = os.system(command)
            if exitCode != 0:
                print(command)
                raise NameError(cyan + "createMnhFromMnsCorrel() : " + bold + red + "An error occured during gdalwarp command to compute MNH Final " + image_mnh_output + ". See error message above." + endC)

            if debug >= 2:
                print(cyan + "createMnhFromMnsCorrel() : " + bold + green + "ETAPE 3/4 - Fin de la création du MNS à partir des données MNS Correl." + endC)

    thread_MNS = threading.Thread(target=MNS_creation)
    thread_MNS.start()
    thread_MNS.join()

    #############
    # Etape 4/4 # Calcul du MNH à partir du MNT RGE ALTI 1M et du MNS MNS Correl
    #############

    if debug >= 2:
        print(cyan + "createMnhFromMnsCorrel() : " + bold + green + "ETAPE 4/4 - Début du calcul du MNH à partir du MNT RGE ALTI 1M et du MNS MNS Correl." + endC)

    expression = "im1b1<=-9999 or im1b1>=9999 or im2b1<=-9999 or im2b1>=9999 ? -1 : (im1b1-im2b1<0 ? 0 : im1b1-im2b1)"
    command = f"otbcli_BandMath -il {output_MNS_raster} {output_MNT_raster} -out '{image_mnh_output}?&nodata=-1' -exp '{expression}'"
    exitCode = os.system(command)
    if exitCode != 0:
        print(command)
        raise NameError(cyan + "createMnhFromMnsCorrel() : " + bold + red + "An error occured during otbcli_BandMath command to compute MNH Final " + image_mnh_output + ". See error message above." + endC)

    if debug >= 2:
        print(cyan + "createMnhFromMnsCorrel() : " + bold + green + "ETAPE 4/4 - Fin du calcul du MNH à partir du MNT RGE ALTI 1M et du MNS MNS Correl." + endC)

    ####################################################################

    # Suppression des fichiers temporaires
    if not save_results_intermediate:
        if debug >= 3:
            print(cyan + "createMnhFromMnsCorrel() : " + endC + "Suppression des fichiers temporaires." + endC)
        deleteDir(temp_directory)
    if not keep_mnt_mns:
        removeFile(output_MNT_raster)
        removeFile(output_MNS_raster)
    if debug >= 2:
        print(cyan + "createMnhFromMnsCorrel() : " + bold + green + "FIN DES TRAITEMENTS" + endC)

    # Mise à jour du log
    ending_event = "createMnhFromMnsCorrel() : Fin du traitement : "
    timeLine(path_time_log, ending_event)

    return 0

########################################################################
# FONCTION createMnhFromLidarHd()                                      #
########################################################################
def createMnhFromLidarHd(vector_emprise_input, image_reference_input, lhd_directory_list, image_mnh_output="", image_ocs_output="", keep_mnt_mns=True, nb_cpus=30, path_time_log="", save_results_intermediate=False, overwrite=True):
    """
    # ROLE :
    #     Création d'un MNH à partir de nuages de points LiDAR HD
    #
    # ENTREES DE LA FONCTION :
    #     vector_emprise_input : fichier vecteur d'entrée, correpondant à l'emprise de la zone d'étude
    #     image_reference_input : fichier raster de référence, permettant de caler le MNH généré à d'autres données raster
    #     lhd_directory_list : liste de répertoires, où sont stockés les nuages de points LiDAR HD. L'ordre des répertoires est important : si la même donnée est dans plusieurs répertoires, le premier sera privilégié.
    #     image_mnh_output : fichier raster de sortie, correpondant au MNH issu des nuages de points LiDAR HD (option par defaut vide "")
    #     image_ocs_output : fichier raster de sortie, correpondant à l OCS 5occupation du sol) issu des nuages de points LiDAR HD (option par defaut vide "")
    #     keep_mnt_mns : choix de garder les MNT et MNS à la fin du traitement. Par défaut, True
    #     nb_cpus : nombre de CPUs à utiliser pour lancer l'exécution en parallèle (les threads, ou tâches, seront alors équitablement répartis sur la ressource).
    #     path_time_log : fichier log de sortie, par défaut vide
    #     save_results_intermediate : conserver les fichiers temporaires, par défaut = False
    #     overwrite : écraser si un fichier existant a le même nom qu'un fichier de sortie, par défaut = True
    #
    # SORTIES DE LA FONCTION :
    #     N.A.
    """
    if debug >= 3:
        print(bold + green + "Création d'un MNH à partir de nuages de points LiDAR HD - Variables dans la fonction :" + endC)
        print(cyan + "createMnhFromLidarHd() : " + endC + "vector_emprise_input : " + str(vector_emprise_input) + endC)
        print(cyan + "createMnhFromLidarHd() : " + endC + "image_reference_input : " + str(image_reference_input) + endC)
        print(cyan + "createMnhFromLidarHd() : " + endC + "lhd_directory_list : " + str(lhd_directory_list) + endC)
        print(cyan + "createMnhFromLidarHd() : " + endC + "image_mnh_output : " + str(image_mnh_output) + endC)
        print(cyan + "createMnhFromLidarHd() : " + endC + "image_ocs_output : " + str(image_ocs_output) + endC)
        print(cyan + "createMnhFromLidarHd() : " + endC + "keep_mnt_mns : " + str(keep_mnt_mns) + endC)
        print(cyan + "createMnhFromLidarHd() : " + endC + "nb_cpus : " + str(nb_cpus) + endC)
        print(cyan + "createMnhFromLidarHd() : " + endC + "path_time_log : " + str(path_time_log) + endC)
        print(cyan + "createMnhFromLidarHd() : " + endC + "save_results_intermediate : " + str(save_results_intermediate) + endC)
        print(cyan + "createMnhFromLidarHd() : " + endC + "overwrite : " + str(overwrite) + endC)

    # Définition des constantes
    EXT_LIST = ['laz','LAZ']
    TEMP_SUFFIX = "_temp"
    TXT_EXT, VRT_EXT, JSON_EXT = ".txt", ".vrt", ".json"
    DTM_TEMP_DIR_BASENAME, DSM_TEMP_DIR_BASENAME, OCS_TEMP_DIR_BASENAME = "MNT_par_dalle", "MNS_par_dalle", "OCS_par_dalle"
    DTM_SUFFIX, DSM_SUFFIX, OCS_SUFFIX = "_MNT", "_MNS", "_OCS"
    SIEVE_SUFFIX = "_sieve"
    FILLNODATA_MD, FILLNODATA_SI = 2000, 10
    INPUT_NODATA, OUTPUT_NODATA = -9999, -1
    OCS_NODATA = 255
    CODAGE_8B = "uint8"
    OCS_SIEVE_THRESHOLD = 4
    OCS_CLASSES = [1, 2, 3, 4, 5, 6, 9, 17, 64, 65]  # Non classé, Sol, Végétation basse, Végétation moyenne, Végétation haute, Bâti, Eau, Tablier de Pont, Sursol perenne, Artefat (nomenclature LiDAR HD IGN)

    # Nombre de cpus disponibles
    num_cpus = getNumberCPU() - 2
    # Si le nombre de CPUs demandé dépasse le nombre de cpus disponibles, il est revu à la baisse et un warning est affiché
    if nb_cpus > num_cpus:
        if debug >= 1:
            print(cyan + "createMnhFromMnsCorrel() : " + bold + yellow + f"Le nombre de threads demandés ({nb_cpus}) est supérieur au nombre de CPUs disponibles ({num_cpus}). Il sera donc réduit." + endC)
        nb_cpus = num_cpus
    # ~ # Obtenir la liste de tous les CPUs disponibles
    # ~ available_cpus = list(range(psutil.cpu_count(logical=True)))
    # ~ # Sélectionner les n premiers CPUs
    # ~ selected_cpus = available_cpus[:nb_cpus]
    # ~ # Appliquer l'affinité au processus actuel
    # ~ p = psutil.Process(os.getpid())
    # ~ p.cpu_affinity(selected_cpus)


    # Mise à jour du log
    starting_event = "createMnhFromLidarHd() : Début du traitement : "
    timeLine(path_time_log, starting_event)
    if debug >= 2:
        print(cyan + "createMnhFromLidarHd() : " + bold + green + "DEBUT DES TRAITEMENTS" + endC)

    # Définition des variables "basename/dirname"
    if image_mnh_output != "" :
        image_output_dirname = os.path.dirname(image_mnh_output)
        image_output_basename = os.path.basename(os.path.splitext(image_mnh_output)[0])
        image_output_extension = os.path.splitext(image_mnh_output)[1]
    else :
        image_output_dirname = os.path.dirname(image_ocs_output)
        image_output_basename = os.path.basename(os.path.splitext(image_ocs_output)[0])
        image_output_extension = os.path.splitext(image_ocs_output)[1]

    # Définition des variables répertoires
    temp_directory = image_output_dirname + os.sep + image_output_basename + TEMP_SUFFIX
    dtm_tiles_directory = temp_directory + os.sep + DTM_TEMP_DIR_BASENAME
    dsm_tiles_directory = temp_directory + os.sep + DSM_TEMP_DIR_BASENAME

    # Définition des variables fichiers
    dtm_to_vrt_files = temp_directory + os.sep + image_output_basename + DTM_SUFFIX + TXT_EXT
    dtm_raster_vrt = temp_directory + os.sep + image_output_basename + DTM_SUFFIX + VRT_EXT
    dtm_raster_temp = temp_directory + os.sep + image_output_basename + DTM_SUFFIX + image_output_extension
    dtm_raster = image_output_dirname + os.sep + image_output_basename + DTM_SUFFIX + image_output_extension

    dsm_to_vrt_files = temp_directory + os.sep + image_output_basename + DSM_SUFFIX + TXT_EXT
    dsm_raster_vrt = temp_directory + os.sep + image_output_basename + DSM_SUFFIX + VRT_EXT
    dsm_raster_temp = temp_directory + os.sep + image_output_basename + DSM_SUFFIX + image_output_extension
    dsm_raster = image_output_dirname + os.sep + image_output_basename + DSM_SUFFIX + image_output_extension

    # Nettoyage des traitements précédents
    if overwrite:
        if debug >= 3:
            print(cyan + "createMnhFromLidarHd() : " + endC + "Nettoyage des traitements précédents." + endC)
  
        removeFile(image_mnh_output)
        if image_ocs_output :
            removeFile(image_ocs_output)
        removeFile(dtm_raster)
        removeFile(dsm_raster)
        cleanTempData(temp_directory)

    else:
        if os.path.exists(image_mnh_output) or os.path.exists(image_ocs_output)  :
            print(cyan + "createMnhFromLidarHd() : " + bold + yellow + "Le fichier de sortie existe déjà et ne sera pas regénéré." + endC)
            raise
        pass

    if not os.path.exists(dtm_tiles_directory):
        os.makedirs(dtm_tiles_directory)
    if not os.path.exists(dsm_tiles_directory):
        os.makedirs(dsm_tiles_directory)

    # Cas des repertoire pour l'OCS
    if image_ocs_output and image_ocs_output != "":
        image_ocs_output_dirname = os.path.dirname(image_ocs_output)
        image_ocs_output_basename = os.path.basename(os.path.splitext(image_ocs_output)[0])
        image_ocs_output_extension = os.path.splitext(image_ocs_output)[1]
        ocs_raster_temp = temp_directory + os.sep + image_ocs_output_basename + OCS_SUFFIX + image_ocs_output_extension
        ocs_raster_sieve = temp_directory + os.sep + image_ocs_output_basename + OCS_SUFFIX + SIEVE_SUFFIX + image_ocs_output_extension
        ocs_tiles_directory = temp_directory + os.sep + OCS_TEMP_DIR_BASENAME
        if not os.path.exists(ocs_tiles_directory):
            os.makedirs(ocs_tiles_directory)

    ####################################################################

    ###########
    # Etape 0 # Préparation des traitements
    ###########

    # Test existence du fichier vecteur d'emprise
    if not os.path.isfile(vector_emprise_input):
        raise NameError(cyan + "createMnhFromLidarHd() : " + bold + red + f"Error: Input vector file {vector_emprise_input} not exists!" + endC)

    # Test existence du fichier raster de référence
    if not os.path.isfile(image_reference_input):
        raise NameError(cyan + "createMnhFromLidarHd() : " + bold + red + f"Error: Input raster file {image_reference_input} not exists!" + endC)

    # Gestion du driver du fichier d'emprise d'étude
    format_vector_list = [ogr.GetDriver(i).GetDescription() for i in range(ogr.GetDriverCount())]
    i = 0
    for input_format_vector in format_vector_list:
        driver = ogr.GetDriverByName(input_format_vector)
        data_source_input = driver.Open(vector_emprise_input, 0)
        if data_source_input is not None:
            data_source_input.Destroy()
            break
        i += 1
    input_format_vector = format_vector_list[i]
    driver = ogr.GetDriverByName(input_format_vector)

    # Gestion de l'emprise d'étude
    data_source_ROI = driver.Open(vector_emprise_input, 0)
    layer_ROI = data_source_ROI.GetLayer()
    feature_ROI = layer_ROI.GetNextFeature()
    geometry_ROI = feature_ROI.GetGeometryRef()

    # Gestion du raster de référence
    xmin_ref, xmax_ref, ymin_ref, ymax_ref = getEmpriseImage(image_reference_input)
    pixel_width, pixel_height = getPixelWidthXYImage(image_reference_input)

    # Gestion des dalles 1 km intersectant la ROI
    LHD_files_list = []
    LHD_files_bounds = {}  # emprise réelle (xmin, xmax, ymin, ymax) de chaque dalle, pour caler PDAL sur la grille de référence
    for lhd_repertory in lhd_directory_list :
        for pointfile in glob.glob(lhd_repertory + os.sep + '*.*'):
            if pointfile.rsplit('.',1)[1] in EXT_LIST :
                with laspy.open(pointfile) as las_info:
                    h = las_info.header
                poly = ogr.Geometry(ogr.wkbPolygon)
                ring = ogr.Geometry(ogr.wkbLinearRing)
                ring.AddPoint(h.mins[0], h.mins[1])
                ring.AddPoint(h.maxs[0], h.mins[1])
                ring.AddPoint(h.maxs[0], h.maxs[1])
                ring.AddPoint(h.mins[0], h.maxs[1])
                ring.AddPoint(h.mins[0], h.mins[1])
                poly.AddGeometry(ring)
                if poly.Intersects(geometry_ROI):
                    LHD_files_list.append(pointfile)
                    LHD_files_bounds[pointfile] = (h.mins[0], h.maxs[0], h.mins[1], h.maxs[1])

    # Calage (snap) d'une emprise de dalle sur la grille du raster de référence : évite le décalage sub-pixellaire
    # que PDAL introduit en calculant sa propre origine à partir de l'étendue réelle des points de chaque dalle.
    def snapBoundsToReferenceGrid(xmin_tile, xmax_tile, ymin_tile, ymax_tile, xmin_ref, ymax_ref, pixel_width, pixel_height):
        def snap(value, origin, pixel_size):
            return origin + round((value - origin) / pixel_size) * pixel_size
        xmin_snap = snap(xmin_tile, xmin_ref, pixel_width)
        xmax_snap = snap(xmax_tile, xmin_ref, pixel_width)
        ymin_snap = snap(ymin_tile, ymax_ref, pixel_height)
        ymax_snap = snap(ymax_tile, ymax_ref, pixel_height)
        return xmin_snap, xmax_snap, ymin_snap, ymax_snap


    if not image_mnh_output or image_mnh_output == "":
        if debug >= 2:
            print(cyan + "createMnhFromLidarHd() : " + bold + yellow + "ETAPE 1/7 ETAPE 2/7 - By passe etape du calcul du MNS et MNT issu de nuages de points LiDAR HD non demander..." + endC)
    else :

        #############
        # Etape 1/7 # Calcul du MNT sur chaque nuage de points
        #############

        if debug >= 2:
            print(cyan + "createMnhFromLidarHd() : " + bold + green + "ETAPE 1/7 - Début du calcul du MNT sur chaque nuage de points." + endC)

        if not os.path.exists(dtm_raster):
            tasks, i = [], 1
            for LHD_file in LHD_files_list:
                LHD_basename = os.path.basename(LHD_file).split(".")[0]
                xmin_tile, xmax_tile, ymin_tile, ymax_tile = LHD_files_bounds[LHD_file]
                xmin_snap, xmax_snap, ymin_snap, ymax_snap = snapBoundsToReferenceGrid(xmin_tile, xmax_tile, ymin_tile, ymax_tile, xmin_ref, ymax_ref, pixel_width, pixel_height)
                DTM_raster_tile = dtm_tiles_directory + os.sep + LHD_basename + DTM_SUFFIX + image_output_extension
                DTM_raster_tile_JSON = dtm_tiles_directory + os.sep + LHD_basename + DTM_SUFFIX + JSON_EXT
                if not os.path.exists(DTM_raster_tile):
                    JSON = """[\n"""
                    JSON += f"""    "{LHD_file}",\n"""
                    JSON += """    {\n"""
                    JSON += """        "type":"filters.assign",\n"""
                    JSON += """        "value": [\n"""
                    JSON += """            "ReturnNumber = 1 WHERE ReturnNumber < 1",\n"""
                    JSON += """            "NumberOfReturns = 1 WHERE NumberOfReturns < 1"\n"""
                    JSON += """        ]\n"""
                    JSON += """    },\n"""
                    JSON += """    {\n"""
                    JSON += """        "type":"filters.smrf",\n"""
                    JSON += """        "ignore":"Classification[0:1],Classification[3:6],Classification[7:7],Classification[8:8],Classification[10:65],Classification[67:255]"\n"""
                    JSON += """    },\n"""
                    JSON += """    {\n"""
                    JSON += """        "type":"filters.range",\n"""
                    JSON += """        "limits":"Classification[2:2],Classification[9:9],Classification[66:66]"\n"""
                    JSON += """    },\n"""
                    JSON += """    {\n"""
                    JSON += """        "type":"writers.gdal",\n"""
                    JSON += f"""        "filename":"{DTM_raster_tile}",\n"""
                    JSON += """        "output_type":"mean",\n"""
                    JSON += """        "gdaldriver":"GTiff",\n"""
                    JSON += f"""        "resolution":{abs(pixel_width)},\n"""
                    JSON += f"""        "bounds":"([{xmin_snap},{xmax_snap}],[{ymin_snap},{ymax_snap}])",\n"""
                    JSON += """        "data_type":"float"\n"""
                    JSON += """    }\n"""
                    JSON += """]\n"""
                    writeTextFile(DTM_raster_tile_JSON, JSON)
                    tasks.append((LHD_file, f"pdal pipeline {DTM_raster_tile_JSON}", i, DTM_raster_tile_JSON))
                else:
                    print(bold + yellow + f"    Le MNT pour le fichier {LHD_file} existe déjà." + endC)
                i += 1
            time.sleep(1)

            def process_command(task):
                LHD_file, command, i, json_path = task
                if debug >= 1:
                    print(bold + green + f"    Traitement MNT de {LHD_file} (dalle {i}/{len(LHD_files_list)})..." + endC)

                # Attente défensive : sur montage réseau (NFS/SMB), un fichier tout juste écrit par le thread principal
                attempts = 0
                while not os.path.exists(json_path) and attempts < 10:
                    time.sleep(0.5)
                    attempts += 1
                if not os.path.exists(json_path):
                    raise NameError(cyan + "createMnhFromLidarHd() : " + bold + red + f"Erreur : fichier JSON introuvable après attente : {json_path}" + endC)

                thread = SubprocessThread(command)
                thread.start()
                thread.join()
                if thread.stderr:
                    raise NameError(cyan + "createMnhFromLidarHd() : " + bold + red + f"Erreur d'exécution MNT de {LHD_file} : {str(thread.stderr)}" + endC)

            if tasks:
                with ThreadPoolExecutor(max_workers=nb_cpus) as executor:
                    results = list(executor.map(process_command, tasks))
            else:
                if debug >= 1:
                    print(bold + red + "Traitement MNT : Aucune tuile à traiter" + endC)

        else:
            print(yellow + "    Le calcul des dalles MNT a déjà été réalisé." + endC)

        if debug >= 2:
            print(cyan + "createMnhFromLidarHd() : " + bold + green + "ETAPE 1/7 - Fin du calcul du MNT sur chaque nuage de points." + endC)

        #############
        # Etape 2/7 # Calcul du MNS sur chaque nuage de points
        #############

        if debug >= 2:
            print(cyan + "createMnhFromLidarHd() : " + bold + green + "ETAPE 2/7 - Début du calcul du MNS sur chaque nuage de points." + endC)

        if not os.path.exists(dsm_raster):
            tasks, i = [], 1
            for LHD_file in LHD_files_list:
                LHD_basename = os.path.basename(LHD_file).split(".")[0]
                xmin_tile, xmax_tile, ymin_tile, ymax_tile = LHD_files_bounds[LHD_file]
                xmin_snap, xmax_snap, ymin_snap, ymax_snap = snapBoundsToReferenceGrid(xmin_tile, xmax_tile, ymin_tile, ymax_tile, xmin_ref, ymax_ref, pixel_width, pixel_height)
                DSM_raster_tile = dsm_tiles_directory + os.sep + LHD_basename + DSM_SUFFIX + image_output_extension
                DSM_raster_tile_JSON = dsm_tiles_directory + os.sep + LHD_basename + DSM_SUFFIX + JSON_EXT
                if not os.path.exists(DSM_raster_tile):
                    JSON = """[\n"""
                    JSON += f"""    "{LHD_file}",\n"""
                    JSON += """    {\n"""
                    JSON += """        "type":"filters.assign",\n"""
                    JSON += """        "value": [\n"""
                    JSON += """            "ReturnNumber = 1 WHERE ReturnNumber < 1",\n"""
                    JSON += """            "NumberOfReturns = 1 WHERE NumberOfReturns < 1"\n"""
                    JSON += """        ]\n"""
                    JSON += """    },\n"""
                    JSON += """    {\n"""
                    JSON += """        "type":"filters.smrf",\n"""
                    JSON += """        "ignore":"Classification[0:1],Classification[7:7],Classification[8:8],Classification[10:16],Classification[18:255]"\n"""
                    JSON += """    },\n"""
                    JSON += """    {\n"""
                    JSON += """        "type":"filters.range",\n"""
                    JSON += """        "limits":"Classification[2:6],Classification[9:9],Classification[17:17]"\n"""
                    JSON += """    },\n"""
                    JSON += """    {\n"""
                    JSON += """        "type":"writers.gdal",\n"""
                    JSON += f"""        "filename":"{DSM_raster_tile}",\n"""
                    JSON += """        "output_type":"mean",\n"""
                    JSON += """        "gdaldriver":"GTiff",\n"""
                    JSON += f"""        "resolution":{abs(pixel_width)},\n"""
                    JSON += f"""        "bounds":"([{xmin_snap},{xmax_snap}],[{ymin_snap},{ymax_snap}])",\n"""
                    JSON += """        "data_type":"float"\n"""
                    JSON += """    }\n"""
                    JSON += """]\n"""
                    writeTextFile(DSM_raster_tile_JSON, JSON)
                    tasks.append((LHD_file, f"pdal pipeline {DSM_raster_tile_JSON}", i, DSM_raster_tile_JSON))
                else:
                    print(bold + yellow + f"    Le MNS pour le fichier {LHD_file} existe déjà." + endC)
                i += 1
            time.sleep(1)

            def process_command(task):
                LHD_file, command, i, json_path = task
                if debug >= 1:
                    print(bold + green + f"    Traitement MNS de {LHD_file} (dalle {i}/{len(LHD_files_list)})..." + endC)

                # Attente défensive : sur montage réseau (NFS/SMB), un fichier tout juste écrit par le thread principal
                attempts = 0
                while not os.path.exists(json_path) and attempts < 10:
                    time.sleep(0.5)
                    attempts += 1
                if not os.path.exists(json_path):
                    raise NameError(cyan + "createMnhFromLidarHd() : " + bold + red + f"Erreur : fichier JSON introuvable après attente : {json_path}" + endC)

                thread = SubprocessThread(command)
                thread.start()
                thread.join()
                if thread.stderr:
                    raise NameError(cyan + "createMnhFromLidarHd() : " + bold + red + f"Erreur d'exécution MNS de {LHD_file} : {str(thread.stderr)}" + endC)

            if tasks:
                with ThreadPoolExecutor(max_workers=nb_cpus) as executor:
                    results = list(executor.map(process_command, tasks))
            else:
                if debug >= 1:
                    print(bold + red + "Traitement MNS : Aucune tuile à traiter" + endC)

        else:
            print(yellow + "    Le calcul des dalles MNS a déjà été réalisé." + endC)

        if debug >= 2:
            print(cyan + "createMnhFromLidarHd() : " + bold + green + "ETAPE 2/7 - Fin du calcul du MNS sur chaque nuage de points." + endC)


    if not image_ocs_output or image_ocs_output == "":
        if debug >= 2:
            print(cyan + "createMnhFromLidarHd() : " + bold + yellow + "ETAPE 3/7 - By passe etape du calcul du OCS sur chaque nuage de points non demander..." + endC)
    else :
        #############
        # Etape 3/7 # Calcul d' OCS sur chaque nuage de points
        #############
        if debug >= 2:
            print(cyan + "createMnhFromLidarHd() : " + bold + green + "ETAPE 3/7 - Début du calcul du OCS sur chaque nuage de points." + endC)

        # NB : writers.gdal ne propose pas de statistique "majorité" pour une dimension catégorielle
        # (seules min/max/mean/idw/count/stdev/all existent). Pour obtenir la vraie classe majoritaire par pixel,
        # on calcule, pour chaque classe d'intérêt, la fraction de points de cette classe (via une dimension
        # indicatrice 0/1 "UserData" et son "mean" par pixel), puis on prend la classe dont la fraction est
        # la plus élevée (argmax des bandes, façon otbcli_BandMath comme pour le MNH).

        if not os.path.exists(image_ocs_output):
            # Calcul, par dalle et par classe, de la fraction de points de la classe (dimension UserData = indicatrice 0/1)
            tasks, i = [], 1
            for LHD_file in LHD_files_list:
                LHD_basename = os.path.basename(LHD_file).split(".")[0]
                xmin_tile, xmax_tile, ymin_tile, ymax_tile = LHD_files_bounds[LHD_file]
                xmin_snap, xmax_snap, ymin_snap, ymax_snap = snapBoundsToReferenceGrid(xmin_tile, xmax_tile, ymin_tile, ymax_tile, xmin_ref, ymax_ref, pixel_width, pixel_height)
                for class_code in OCS_CLASSES:
                    OCS_raster_tile = ocs_tiles_directory + os.sep + LHD_basename + OCS_SUFFIX + f"_C{class_code}" + image_ocs_output_extension
                    OCS_raster_tile_JSON = ocs_tiles_directory + os.sep + LHD_basename + OCS_SUFFIX + f"_C{class_code}" + JSON_EXT
                    if not os.path.exists(OCS_raster_tile):
                        JSON = """[\n"""
                        JSON += f"""    "{LHD_file}",\n"""
                        JSON += """    {\n"""
                        JSON += """        "type":"filters.assign",\n"""
                        JSON += """        "value": [\n"""
                        JSON += """            "ReturnNumber = 1 WHERE ReturnNumber < 1",\n"""
                        JSON += """            "NumberOfReturns = 1 WHERE NumberOfReturns < 1"\n"""
                        JSON += """        ]\n"""
                        JSON += """    },\n"""
                        JSON += """    {\n"""
                        JSON += """        "type":"filters.assign",\n"""
                        JSON += """        "value": [\n"""
                        JSON += """            "UserData = 0",\n"""
                        JSON += f"""            "UserData = 1 WHERE Classification == {class_code}"\n"""
                        JSON += """        ]\n"""
                        JSON += """    },\n"""
                        JSON += """    {\n"""
                        JSON += """        "type":"writers.gdal",\n"""
                        JSON += f"""        "filename":"{OCS_raster_tile}",\n"""
                        JSON += """        "dimension":"UserData",\n"""
                        JSON += """        "output_type":"mean",\n"""
                        JSON += """        "gdaldriver":"GTiff",\n"""
                        JSON += f"""        "resolution":{abs(pixel_width)},\n"""
                        JSON += f"""        "bounds":"([{xmin_snap},{xmax_snap}],[{ymin_snap},{ymax_snap}])",\n"""
                        JSON += """        "data_type":"float",\n"""
                        JSON += f"""        "nodata":{INPUT_NODATA}\n"""
                        JSON += """    }\n"""
                        JSON += """]\n"""
                        writeTextFile(OCS_raster_tile_JSON, JSON)
                        tasks.append((LHD_file, class_code, f"pdal pipeline {OCS_raster_tile_JSON}", i, OCS_raster_tile_JSON))
                    else:
                        print(bold + yellow + f"    Le raster de fraction de la classe {class_code} pour le fichier {LHD_file} existe déjà." + endC)
                    i += 1
            time.sleep(1)

            def process_command_ocs(task):
                LHD_file, class_code, command, i, json_path = task
                if debug >= 1:
                    print(bold + green + f"    Traitement classe {class_code} de {LHD_file} (tâche {i}/{len(LHD_files_list) * len(OCS_CLASSES)})..." + endC)

                # Attente défensive : sur montage réseau (NFS/SMB), un fichier tout juste écrit par le thread principal
                attempts = 0
                while not os.path.exists(json_path) and attempts < 10:
                    time.sleep(0.5)
                    attempts += 1
                if not os.path.exists(json_path):
                    raise NameError(cyan + "createMnhFromLidarHd() : " + bold + red + f"Erreur : fichier JSON introuvable après attente : {json_path}" + endC)

                thread = SubprocessThread(command)
                thread.start()
                thread.join()
                if thread.stderr:
                    raise NameError(cyan + "createMnhFromLidarHd() : " + bold + red + f"Erreur d'exécution classe {class_code} de {LHD_file} : {str(thread.stderr)}" + endC)

            if tasks:
                with ThreadPoolExecutor(max_workers=nb_cpus) as executor:
                    results = list(executor.map(process_command_ocs, tasks))
            else:
                if debug >= 1:
                    print(bold + red + "Traitement occupation du sol : Aucune tuile à traiter" + endC)

        else:
            print(yellow + "    Le calcul des dalles OCS a déjà été réalisé." + endC)

        if debug >= 2:
            print(cyan + "createMnhFromLidarHd() : " + bold + green + "ETAPE 3/7 - Fin du calcul des OCS sur chaque nuage de points." + endC)


    if not image_ocs_output or image_ocs_output == "":
        if debug >= 2:
            print(cyan + "createMnhFromLidarHd() : " + bold + yellow + "ETAPE 4/7 - By passe étape assemblage des dalles OCS non demander..." + endC)
    else :

        #############
        # Etape 4/7 # Assemblage des dalles OCS
        #############
        if debug >= 2:
            print(cyan + "createMnhFromLidarHd() : " + bold + green + "ETAPE 4/7 - Début de l'assemblage des dalles OCS." + endC)

        # Etape Assemblage des VRT
        ##########################

        # Assemblage pour chaque classe, des dalles en VRT
        if not os.path.exists(ocs_raster_temp):
            ocs_class_vrt_list = []
            for class_code in OCS_CLASSES:
                ocs_class_to_vrt_files = temp_directory + os.sep + image_ocs_output_basename + OCS_SUFFIX + f"_C{class_code}" + TXT_EXT
                ocs_class_vrt = temp_directory + os.sep + image_ocs_output_basename + OCS_SUFFIX + f"_C{class_code}" + VRT_EXT
                if not os.path.exists(ocs_class_vrt):
                    VRT_files_list = ""
                    for CLASS_raster in glob.glob(ocs_tiles_directory + os.sep + f"*{OCS_SUFFIX}_C{class_code}{image_ocs_output_extension}"):
                        VRT_files_list += CLASS_raster + "\n"
                    writeTextFile(ocs_class_to_vrt_files, VRT_files_list)

                    command = f"gdalbuildvrt -input_file_list {ocs_class_to_vrt_files} {ocs_class_vrt}"
                    exitCode = os.system(command)
                    if exitCode != 0:
                        print(command)
                        raise NameError(cyan + "createMnhFromLidarHd() : " + bold + red + f"An error occured during gdalbuildvrt command for class {class_code} to compute occupation du sol " + image_ocs_output + ". See error message above." + endC)
                ocs_class_vrt_list.append(ocs_class_vrt)

            # Empilement des VRT par classe en un unique raster multi-bandes (1 bande = 1 classe, dans l'ordre de OCS_CLASSES)
            ocs_stack_vrt = temp_directory + os.sep + image_ocs_output_basename + OCS_SUFFIX + "_stack" + VRT_EXT
            if not os.path.exists(ocs_stack_vrt):
                command = f"gdalbuildvrt -separate {ocs_stack_vrt} " + " ".join(ocs_class_vrt_list)
                exitCode = os.system(command)
                if exitCode != 0:
                    print(command)
                    raise NameError(cyan + "createMnhFromLidarHd() : " + bold + red + "An error occured during gdalbuildvrt -separate command to compute occupation du sol " + image_ocs_output + ". See error message above." + endC)

            # Classe majoritaire par pixel = classe dont la fraction de points (bande) est la plus élevée (argmax)
            def buildMajorityExpression(classes_list, nodata_val, out_nodata_val):
                def argmaxExpression(remaining_indices):
                    idx = remaining_indices[0]
                    if len(remaining_indices) == 1:
                        return str(classes_list[idx - 1])
                    rest = remaining_indices[1:]
                    conditions = " and ".join([f"im1b{idx}>=im1b{j}" for j in rest])
                    return f"({conditions} ? {classes_list[idx - 1]} : {argmaxExpression(rest)})"
                band_indices = list(range(1, len(classes_list) + 1))
                return f"im1b1=={nodata_val} ? {out_nodata_val} : {argmaxExpression(band_indices)}"

            expression_ocs = buildMajorityExpression(OCS_CLASSES, INPUT_NODATA, OCS_NODATA)
            command = f"otbcli_BandMath -il {ocs_stack_vrt} -out '{ocs_raster_temp}?&nodata={OCS_NODATA}' {CODAGE_8B} -exp '{expression_ocs}'"
            exitCode = os.system(command)
            if exitCode != 0:
                print(command)
                raise NameError(cyan + "createMnhFromLidarHd() : " + bold + red + "An error occured during otbcli_BandMath command to compute occupation du sol " + image_ocs_output + ". See error message above." + endC)

        else:
            print(yellow + "    L'assemblage des VRT OCS a déjà été réalisé." + endC)

        # Etape Nettoyage du raster OCS
        ###############################

        # Nettoyage des petits amas de pixels isolés (bruit de classification) - gdal_fillnodata.py inadapté ici (donnée catégorielle)
        if not os.path.exists(ocs_raster_sieve):
            command = f"gdal_sieve.py -st {OCS_SIEVE_THRESHOLD} -8 -nomask -of GTiff {ocs_raster_temp} {ocs_raster_sieve}"
            exitCode = os.system(command)
            if exitCode != 0:
                print(command)
                raise NameError(cyan + "createMnhFromLidarHd() : " + bold + red + "An error occured during gdal_sieve command to compute occupation du sol " + image_ocs_output + ". See error message above." + endC)
        else:
            print(yellow + "    Le nettoyage du raster OCS a déjà été réalisé." + endC)

        # Etape découpage du raster
        ###########################

        # Découpe sur l'emprise, calée sur le raster de référence : rééchantillonnage "near" obligatoire (donnée catégorielle)
        if not os.path.exists(image_ocs_output):
            command = f"gdalwarp -multi -wo NUM_THREADS={nb_cpus} -co NUM_THREADS={nb_cpus} -co BIGTIFF=YES -co TILED=YES -wm 4096 --config GDAL_CACHEMAX 4096 --config CPL_DEBUG OFF -r near -te {xmin_ref} {ymin_ref} {xmax_ref} {ymax_ref} -tr {pixel_width} {pixel_height} -tap -cutline {vector_emprise_input} {ocs_raster_sieve} {image_ocs_output}"
            exitCode = os.system(command)
            if exitCode != 0:
                print(command)
                raise NameError(cyan + "createMnhFromLidarHd() : " + bold + red + "An error occured during gdalwarp command to compute occupation du sol " + image_ocs_output + ". See error message above." + endC)
        else:
            print(yellow + "    Le raster d'occupation du sol a déjà été calculé." + endC)

        if debug >= 2:
            print(cyan + "createMnhFromLidarHd() : " + bold + green + "ETAPE 4/7 - Fin de l'assemblage des dalles OCS." + endC)

    if not image_mnh_output or image_mnh_output == "":
        if debug >= 2:
            print(cyan + "createMnhFromLidarHd() : " + bold + yellow + "ETAPE 5/7 ETAPE 6/7 ETAPE 7/7 - By passe etape du calcul du MNH issu de nuages de points LiDAR HD non demander..." + endC)
    else :

        #############
        # Etape 5/7 # Assemblage des dalles MNT
        #############

        if debug >= 2:
            print(cyan + "createMnhFromLidarHd() : " + bold + green + "ETAPE 5/7 - Début de l'assemblage des dalles MNT." + endC)

        if not os.path.exists(dtm_raster):
            if debug >= 3:
                print(bold + green + "    Assemblage des dalles MNT issues des nuages de points." + endC)

            if not os.path.exists(dtm_raster_temp):
                if not os.path.exists(dtm_raster_vrt):
                    VRT_files_list = ""
                    for DTM_raster in glob.glob(dtm_tiles_directory + os.sep + "*" + image_output_extension):
                        VRT_files_list += DTM_raster + "\n"
                    writeTextFile(dtm_to_vrt_files, VRT_files_list)

                    command = f"gdalbuildvrt -input_file_list {dtm_to_vrt_files} {dtm_raster_vrt}"
                    exitCode = os.system(command)
                    if exitCode != 0:
                       print(command)
                       raise NameError(cyan + "createMnhFromLidarHd() : " + bold + red + "An error occured during gdalbuildvrt command to compute MNH Final " + image_mnh_output + ". See error message above." + endC)

                command = f"gdal_fillnodata.py -md {FILLNODATA_MD} -si {FILLNODATA_SI} {dtm_raster_vrt} {dtm_raster_temp}"
                exitCode = os.system(command)
                if exitCode != 0:
                   print(command)
                   raise NameError(cyan + "createMnhFromLidarHd() : " + bold + red + "An error occured during gdal_fillnodata command to compute MNH Final" + image_mnh_output + ". See error message above." + endC)

            command =  f"gdalwarp -multi -wo NUM_THREADS={nb_cpus} -co NUM_THREADS={nb_cpus} -co BIGTIFF=YES -co TILED=YES -wm 4096 --config GDAL_CACHEMAX 4096 --config CPL_DEBUG OFF -te {xmin_ref} {ymin_ref} {xmax_ref} {ymax_ref} -tr {pixel_width} {pixel_height} -tap -cutline {vector_emprise_input} {dtm_raster_temp} {dtm_raster}"
            exitCode = os.system(command)
            if exitCode != 0:
                print(command)
                raise NameError(cyan + "createMnhFromLidarHd() : " + bold + red + "An error occured during gdalwarp command to compute MNH Final" + image_mnh_output + ". See error message above." + endC)

        else:
            print(yellow + "    L'assemblage des dalles MNT a déjà été réalisé." + endC)

        if debug >= 2:
            print(cyan + "createMnhFromLidarHd() : " + bold + green + "ETAPE 5/7 - Fin de l'assemblage des dalles MNT." + endC)

        #############
        # Etape 6/7 # Assemblage des dalles MNS
        #############

        if debug >= 2:
            print(cyan + "createMnhFromLidarHd() : " + bold + green + "ETAPE 6/7 - Début de l'assemblage des dalles MNS." + endC)

        if not os.path.exists(dsm_raster):
            if debug >= 3:
                print(bold + green + "    Assemblage des dalles MNS issues des nuages de points." + endC)

            if not os.path.exists(dsm_raster_temp):
                if not os.path.exists(dsm_raster_vrt):
                    VRT_files_list = ""
                    for DSM_raster in glob.glob(dsm_tiles_directory + os.sep + "*" + image_output_extension):
                        VRT_files_list += DSM_raster + "\n"
                    writeTextFile(dsm_to_vrt_files, VRT_files_list)

                    command = f"gdalbuildvrt -input_file_list {dsm_to_vrt_files} {dsm_raster_vrt}"
                    exitCode = os.system(command)
                    if exitCode != 0:
                        print(command)
                        raise NameError(cyan + "createMnhFromLidarHd() : " + bold + red + "An error occured during gdalbuildvrt command to compute MNH Final " + image_mnh_output + ". See error message above." + endC)

                command = f"gdal_fillnodata.py -md {FILLNODATA_MD} -si {FILLNODATA_SI} {dsm_raster_vrt} {dsm_raster_temp}"
                exitCode = os.system(command)
                if exitCode != 0:
                   print(command)
                   raise NameError(cyan + "createMnhFromLidarHd() : " + bold + red + "An error occured during gdal_fillnodata command to compute MNH Final " + image_mnh_output + ". See error message above." + endC)

            command = f"gdalwarp -multi -wo NUM_THREADS={nb_cpus} -co NUM_THREADS={nb_cpus} -co BIGTIFF=YES -co TILED=YES -wm 4096 --config GDAL_CACHEMAX 4096 --config CPL_DEBUG OFF -te {xmin_ref} {ymin_ref} {xmax_ref} {ymax_ref} -tr {pixel_width} {pixel_height} -tap -cutline {vector_emprise_input} {dsm_raster_temp} {dsm_raster}"
            exitCode = os.system(command)
            if exitCode != 0:
                print(command)
                raise NameError(cyan + "createMnhFromLidarHd() : " + bold + red + "An error occured during gdalwarp command to compute MNH Final " + image_mnh_output + ". See error message above." + endC)

        else:
            print(yellow + "    L'assemblage des dalles MNS a déjà été réalisé." + endC)

        if debug >= 2:
            print(cyan + "createMnhFromLidarHd() : " + bold + green + "ETAPE 6/7 - Fin de l'assemblage des dalles MNS." + endC)

        #############
        # Etape 7/7 # Calcul du MNH issu de nuages de points LiDAR HD
        #############

        if debug >= 2:
            print(cyan + "createMnhFromLidarHd() : " + bold + green + "ETAPE 7/7 - Début du calcul du MNH issu de nuages de points LiDAR HD." + endC)

        expression = f"im1b1=={INPUT_NODATA} or im2b1=={INPUT_NODATA} ? {OUTPUT_NODATA} : (im1b1-im2b1<0 ? 0 : im1b1-im2b1)"
        command = f"otbcli_BandMath -il {dsm_raster} {dtm_raster} -out '{image_mnh_output}?&nodata={OUTPUT_NODATA}' -exp '{expression}'"
        exitCode = os.system(command)
        if exitCode != 0:
            print(command)
            raise NameError(cyan + "createMnhFromLidarHd() : " + bold + red + "An error occured during otbcli_BandMath command to compute MNH Final " + image_mnh_output + ". See error message above." + endC)

        if debug >= 2:
            print(cyan + "createMnhFromLidarHd() : " + bold + green + "ETAPE 7/7 - Fin du calcul du MNH issu de nuages de points LiDAR HD." + endC)
    
    ####################################################################

    # Suppression des fichiers temporaires
    if not save_results_intermediate:
        if debug >= 3:
            print(cyan + "createMnhFromLidarHd() : " + endC + "Suppression des fichiers temporaires." + endC)
  
        deleteDir(temp_directory)
        if not keep_mnt_mns:
            removeFile(dtm_raster)
            removeFile(dsm_raster)

    if debug >= 2:
        print(cyan + "createMnhFromLidarHd() : " + bold + green + "FIN DES TRAITEMENTS" + endC)

    # Mise à jour du log
    ending_event = "createMnhFromLidarHd() : Fin du traitement : "
    timeLine(path_time_log, ending_event)

    return 0

###########################################################################################################################################
# MISE EN PLACE DU PARSER                                                                                                                 #
###########################################################################################################################################

# Code executé seulement dans le cas ou le script est lancé depuis une ligne de commande
# Il n'est pas executé lors d'un import MnhCreation.py
# Exemples de lancement en ligne de commande :
# python -m MnhCreation -is /mnt/RAM_disk/MNS_50cm.tif -it /mnt/RAM_disk/MNT_1m.tif -ithr /mnt/Data/10_Agents_travaux_en_cours/Gilles/Test_QualityMNS/Bordeaux_Metropole_Est_NDVI.tif -v /mnt/RAM_disk/emprise2.shp -o /mnt/RAM_disk/MNH_zone_test.tif -bias 0.8  -ibdrl /mnt/Geomatique/REF_GEO/BD_Topo/D33/ED16/SHP/1_DONNEES_LIVRAISON/A_VOIES_COMM_ROUTE/N_ROUTE_PRIMAIRE_BDT_033.SHP /mnt/Geomatique/REF_GEO/BD_Topo/D33/ED16/SHP/1_DONNEES_LIVRAISON/A_VOIES_COMM_ROUTE/N_ROUTE_SECONDAIRE_BDT_033.SHP -bufrl 5.0 3.0  -sqlrl "FRANCHISST != 'Tunnel'":"FRANCHISST != 'Tunnel'" -thrval 0.25 -log /mnt/RAM_disk/fichierTestLog.txt
# python -m MnhCreation -is /mnt/Geomatique/REF_DTER_OCC/MNS_Correl -it /mnt/Geomatique/REF_DTER_OCC/RGE_ALTI/RGE_ALTI_1M -iref /mnt/RAM_disk/MnhCreationFromMnsCorrel/reference.tif -v /mnt/RAM_disk/MnhCreationFromMnsCorrel/ROI.shp -o /mnt/RAM_disk/MnhCreationFromMnsCorrel/MNH.tif -year 2022 -zone FXX
# python -m MnhCreation -lhddl /mnt/RAM_disk/MnhCreationFromLidarHd/data_LiDAR_HD/nuages_de_points /mnt/Geomatique/REF_DTER_OCC/LiDAR_HD/nuages_de_points -iref /mnt/RAM_disk/MnhCreationFromLidarHd/reference.tif -v /mnt/RAM_disk/MnhCreationFromLidarHd/ROI.shp -o /mnt/RAM_disk/MnhCreationFromLidarHd/MNH.tif

def main(gui=False):

    # Définition des différents paramètres du parser
    parser = argparse.ArgumentParser(formatter_class=argparse.RawTextHelpFormatter,  prog="MnhCreation", description="\
    Info : Create MNH raster file from difference between MNS et MNT. \n\
    Objectif : Creer un MNH fichier raster difference du MNS et du MNT. \n\
    Example : python -m MnhCreation -is /mnt/RAM_disk/MNS_50cm.tif  \n\
                                    -it /mnt/RAM_disk/MNT_1m.tif  \n\
                                    -ithr /mnt/Data/10_Agents_travaux_en_cours/Gilles/Test_QualityMNS/Bordeaux_Metropole_Est_NDVI.tif  \n\
                                    -v /mnt/RAM_disk/emprise2.shp  \n\
                                    -o /mnt/RAM_disk/MNH_zone_test.tif  \n\
                                    -bias 0.8   \n\
                                    -ibdrl /mnt/Geomatique/REF_GEO/BD_Topo/D33/ED16/SHP/1_DONNEES_LIVRAISON/A_VOIES_COMM_ROUTE/N_ROUTE_PRIMAIRE_BDT_033.SHP  \n\
                                           /mnt/Geomatique/REF_GEO/BD_Topo/D33/ED16/SHP/1_DONNEES_LIVRAISON/A_VOIES_COMM_ROUTE/N_ROUTE_SECONDAIRE_BDT_033.SHP  \n\
                                    -bufrl 5.0 3.0   \n\
                                    -thrval 0.25  \n\
                                    -ibdbl /mnt/Geomatique/REF_GEO/BD_Topo/D33/ED16/SHP/1_DONNEES_LIVRAISON/E_BATI/N_BATI_INDIFFERENCIE_BDT_033.SHP \n\
                                           /mnt/Geomatique/REF_GEO/BD_Topo/D33/ED16/SHP/1_DONNEES_LIVRAISON/E_BATI/N_BATI_INDUSTRIEL_BDT_033.SHP \n\
                                           /mnt/Geomatique/REF_GEO/BD_Topo/D33/ED16/SHP/1_DONNEES_LIVRAISON/E_BATI/N_BATI_REMARQUABLE_BDT_033.SHP \n\
                                    -deltah 2.0  \n\
                                    -log /mnt/RAM_disk/fichierTestLog.txt \n\
              python -m MnhCreation -is /mnt/Geomatique/REF_DTER_OCC/IGN/MNS_Correl \n\
                                    -it /mnt/Geomatique/REF_DTER_OCC/IGN/RGE_ALTI/RGE_ALTI_1M \n\
                                    -iref /mnt/RAM_disk/MnhCreationFromMnsCorrel/reference.tif \n\
                                    -v /mnt/RAM_disk/MnhCreationFromMnsCorrel/ROI.shp \n\
                                    -o /mnt/RAM_disk/MnhCreationFromMnsCorrel/MNH.tif \n\
                                    -year 2026 \n\
                                    -zone FXX \n\
                                    -cpus 30 \n\
              python -m MnhCreation -lhddl /mnt/RAM_disk/MnhCreationFromLidarHd/data_LiDAR_HD/nuages_de_points /mnt/Geomatique/REF_DTER_OCC/LiDAR_HD/nuages_de_points \n\
                                    -iref /mnt/RAM_disk/MnhCreationFromLidarHd/reference.tif \n\
                                    -v /mnt/RAM_disk/MnhCreationFromLidarHd/ROI.shp \n\
                                    -o /mnt/RAM_disk/MnhCreationFromLidarHd/MNH.tif \n\
                                    -cpus 30")

    parser.add_argument('-is','--image_mns_input',default="",help="Image MNS input, or Input MNS archives directory for MNH creation with MNS Correl.", type=str, required=False)
    parser.add_argument('-it','--image_mnt_input',default="",help="Image MNT input, or Input MNT archives directory for MNH creation with MNS Correl.", type=str, required=False)
    parser.add_argument("-lhddl", "--lhd_directory_list", default=None, nargs="+", type=str, required=False, help="List of folders, containing LiDAR HD points clouds files.")
    parser.add_argument('-ithr','--image_threshold_input',default="",help="Image threshold BD road input", type=str, required=False)
    parser.add_argument('-iref','--image_reference_input',default="",help="Input reference image for MNH creation with MNS Correl.", type=str, required=False)
    parser.add_argument('-v','--vector_emprise_input',default="",help="Input emprise vector study.", type=str, required=True)
    parser.add_argument('-o','--image_mnh_output',default="",help="MNH (Model Numerique de Hauteur) image output.", type=str, required=False)
    parser.add_argument('-ocs','--image_ocs_output',default="",help="OCS (OCupation du Sol)image output classified only in case data LidarHD.", type=str, required=False)
    parser.add_argument('-auto','--automatic',action='store_true',default=False,help="Select mode automatic with out user. By default, False", required=False)
    parser.add_argument('-ibdrl','--bd_road_vector_input_list',default=None,nargs="+",help="List containt road bd vector input concatened to create vector road", type=str, required=False)
    parser.add_argument('-bufrl','--bd_road_buff_list',default=None,nargs='+',help="List containt value buffer for road bd vector input.ex 1.0 2.0 5.3", type=float, required=False)
    parser.add_argument('-sqlrl','--sql_road_expression_list',default=None,help="List containt sql expression to filter road db input (separator is ':' and not used \" for string value)", type=str, required=False)
    parser.add_argument('-ibdbl','--bd_build_vector_input_list',default=None,nargs="+",help="List containt build bd vector input concatened to create vector sample", type=str, required=False)
    parser.add_argument('-bias','--height_bias',default=0.0,help="Value of height bias to compute MNH : 0 ",type=float, required=False)
    parser.add_argument('-thrval','--threshold_bd_value',default=0.25,help="Parameter value of threshold  BD road file. By default : 0.25", type=float, required=False)
    parser.add_argument('-deltah','--threshold_delta_h',default=2.0,help="Value of threshold compute delta H between BUILD and MNH, Default : 2.0 m ",type=float, required=False)
    parser.add_argument('-modi','--mode_interpolation',default="default",help="Option : Mode interpolation used (Choice of : 'Default mode (default)', 'Pleiades mode (phr)'). By default, 'default'.", type=str, required=False)
    parser.add_argument('-methi','--method_interpolation',default="bco",help="Option : Algo method interpolation used (Choice of : 'Bicubic interpolation (bco)', 'Nearest Neighbor interpolation (nn)', 'Linear interpolation (linear)'). By default, 'bco'.", type=str, required=False)
    parser.add_argument('-interp.bco.r','--interpolation_bco_radius',default=2,help="Option : Radius for bicubic interpolation parameter", type=int, required=False)
    parser.add_argument('-simp','--simplify_vector_param',default=10.0,help="Parameter of polygons simplification. By default : 10.0", type=float, required=False)
    parser.add_argument('-year', '--year', choices=range(2000,2050), default=2026, type=int, required=False, help="Year to be treated to produce MNH with MNS Correl. Default: 2026.")
    parser.add_argument('-zone', '--zone', choices=["FXX","GLP","MTQ","GUF","REU","MYT","SPM","BLM","MAF"], default="FXX", type=str, required=False, help="Zone to be treated to produce MNH with MNS Correl. Default: 'FXX'.")
    parser.add_argument("-nsdm", "--keep_mnt_mns", action="store_false", default=True, required=False, help="Keep temporary DTM and DSM from MNS Correl or LiDAR HD process. Default: True.")
    parser.add_argument("-epsg",'--epsg',default=0,help="Option : Projection parameter of data if 0 used projection of raster file", type=int, required=False)
    parser.add_argument("-ndv",'--no_data_value',default=0,help="Option : Pixel value for raster file to no data, default : 0 ", type=int, required=False)
    parser.add_argument('-ram','--ram_otb',default=0,help="Ram available for processing otb applications (in MB)", type=int, required=False)
    parser.add_argument('-cpus','--nb_cpus',default=30,help="Number of CPUs available for processing all treatments", type=int, required=False)
    parser.add_argument('-raf','--format_raster', default="GTiff", help="Option : Format output image, by default : GTiff (GTiff, HFA...)", type=str, required=False)
    parser.add_argument('-vef','--format_vector', default="ESRI Shapefile",help="Format of the output file.", type=str, required=False)
    parser.add_argument('-rae','--extension_raster', default=".tif", help="Option : Extension file for image raster. By default : '.tif'", type=str, required=False)
    parser.add_argument('-vee','--extension_vector',default=".shp",help="Option : Extension file for vector. By default : '.shp'", type=str, required=False)
    parser.add_argument('-log','--path_time_log',default="",help="Name of log", type=str, required=False)
    parser.add_argument('-sav','--save_results_inter',action='store_true',default=False,help="Save or delete intermediate result after the process. By default, False", required=False)
    parser.add_argument('-now','--overwrite',action='store_false',default=True,help="Overwrite files with same names. By default, True", required=False)
    parser.add_argument('-debug','--debug',default=3,help="Option : Value of level debug trace, default : 3 ",type=int, required=False)
    args = displayIHM(gui, parser)

    # RECUPERATION DES ARGUMENTS

    # Récupération de l'image MNS d'entrée/du répertoire de stockage des archives MNS Correl
    if args.image_mns_input != None:
        image_mns_input = args.image_mns_input
        # ~ if not os.path.exists(image_mns_input):
            # ~ raise NameError (cyan + "MnhCreation : " + bold + red  + "File/Directory %s not exists!" %(image_mns_input) + endC)

    # Récupération de l'image MNT d'entrée/du répertoire de stockage des archives RGE ALTI 1M
    if args.image_mnt_input != None:
        image_mnt_input = args.image_mnt_input
        # ~ if not os.path.exists(image_mnt_input):
            # ~ raise NameError (cyan + "MnhCreation : " + bold + red  + "File/Directory %s not exists!" %(image_mnt_input) + endC)

    # Récupération de la liste des répertoires de stockage des nuages de points LiDAR HD
    if args.lhd_directory_list != None:
        lhd_directory_list = args.lhd_directory_list
    else :
        lhd_directory_list = []

    # Récupération de l'image de filtrage d'entrée
    if args.image_threshold_input != None:
        image_threshold_input = args.image_threshold_input

    # Récupération de l'image de référence d'entrée
    if args.image_reference_input != None:
        image_reference_input = args.image_reference_input

    # Récupération du vecteur d'entrée
    if args.vector_emprise_input != None :
        vector_emprise_input = args.vector_emprise_input
        if not os.path.isfile(vector_emprise_input):
            raise NameError (cyan + "MnhCreation : " + bold + red  + "File %s not exists!" %(vector_emprise_input) + endC)

    # Récupération de l'image MNT de sortie
    if args.image_mnh_output!= None:
        image_mnh_output=args.image_mnh_output

    # Récupération de l'image OCS de sortie dans le cas du LidarHD
    if args.image_ocs_output!= None:
        image_ocs_output=args.image_ocs_output

    # Récupération de la valeur du mode automatique
    if args.automatic!= None:
        automatic = args.automatic

    # Récupération des vecteurs de bd routes
    if args.bd_road_vector_input_list != None :
        bd_road_vector_input_list = args.bd_road_vector_input_list
    else :
        bd_road_vector_input_list = []

    # liste des valeurs des buffers associés au traitement des vecteurs de bd routes
    if args.bd_road_buff_list != None:
        bd_road_buff_list = args.bd_road_buff_list
        if len(bd_road_buff_list) != len(bd_road_vector_input_list) :
             raise NameError (cyan + "MacroSamplesCreation : " + bold + red  + "List buffer value  size %d is differente at size bd road vector input list!" %(len(bd_road_buff_list)) + endC)
    else :
        bd_road_buff_list = []

    # liste des expression sql pour filtrer les vecteurs de bd routes
    if args.sql_road_expression_list != None:
        sql_road_expression_list = args.sql_road_expression_list.replace('"','').split(":")
        if len(sql_road_expression_list) != len(bd_road_vector_input_list) :
             raise NameError (cyan + "MacroSamplesCreation : " + bold + red  + "List sql expression size %d is differente at size bd road vector input list!" %(len(sql_road_expression_list)) + endC)
    else :
        sql_road_expression_list = []

    # Récupération des vecteurs de bd bati
    if args.bd_build_vector_input_list != None :
        bd_build_vector_input_list = args.bd_build_vector_input_list
    else :
        bd_build_vector_input_list = []

    # Récupération de la valeur du biais en hauteur
    if args.height_bias != None:
        height_bias = args.height_bias

    # Paramettre valeur de seuillage de la BD route
    if args.threshold_bd_value != None:
        threshold_bd_value = args.threshold_bd_value

    # Récupération de la valeur de seuillage du delta H
    if args.threshold_delta_h != None:
        threshold_delta_h = args.threshold_delta_h

    # Récupération du parametre mode interpolation
    if args.mode_interpolation != None:
        mode_interpolation = args.mode_interpolation

    # Récupération du parametre methode interpolation
    if args.method_interpolation != None:
        method_interpolation = args.method_interpolation

    # Récupération du parametre radius pour l'interpolation bicubic
    if args.interpolation_bco_radius!= None:
        interpolation_bco_radius = args.interpolation_bco_radius

    # Récupération du parametre simplify_vector_param
    if args.simplify_vector_param != None:
        simplify_vector_param = args.simplify_vector_param

    # Récupération des paramètres liés à la production MNH à partir de MNS Correl
    if args.year != None:
        year = args.year
    if args.zone != None:
        zone = args.zone

    # Récupération du paramètre de conservation des MNT et MNS temporaires (cas MNS Correl ou LiDAR HD)
    if args.keep_mnt_mns != None:
        keep_mnt_mns = args.keep_mnt_mns

    # Paramettre de projection
    if args.epsg != None:
        epsg = args.epsg

    # Paramettre des no data
    if args.no_data_value != None:
        no_data_value = args.no_data_value

    # Récupération du parametre ram
    if args.ram_otb != None:
        ram_otb = args.ram_otb

    # Récupération du nombre de CPUs aloués
    if args.nb_cpus != None:
        nb_cpus = args.nb_cpus

    # Paramètre format des images de sortie
    if args.format_raster != None:
        format_raster = args.format_raster

    # Récupération du format du fichier de sortie
    if args.format_vector != None :
        format_vector = args.format_vector

    # Paramètre de l'extension des images rasters
    if args.extension_raster != None:
        extension_raster = args.extension_raster

    # Récupération de l'extension des fichiers vecteurs
    if args.extension_vector != None:
        extension_vector = args.extension_vector

    # Récupération du nom du fichier log
    if args.path_time_log!= None:
        path_time_log = args.path_time_log

    # Récupération de l'option écrasement
    if args.save_results_inter != None:
        save_results_intermediate = args.save_results_inter

    if args.overwrite!= None:
        overwrite = args.overwrite

    # Récupération de l'option niveau de debug
    if args.debug!= None:
        global debug
        debug = args.debug

    if debug >= 3:
        print(bold + green + "MnhCreation : Variables dans le parser" + endC)
        print(cyan + "MnhCreation : " + endC + "image_mns_input : " + str(image_mns_input) + endC)
        print(cyan + "MnhCreation : " + endC + "image_mnt_input : " + str(image_mnt_input) + endC)
        print(cyan + "MnhCreation : " + endC + "lhd_directory_list : " + str(lhd_directory_list) + endC)
        print(cyan + "MnhCreation : " + endC + "image_threshold_input : " + str(image_threshold_input) + endC)
        print(cyan + "MnhCreation : " + endC + "image_reference_input : " + str(image_reference_input) + endC)
        print(cyan + "MnhCreation : " + endC + "vector_emprise_input : " + str(vector_emprise_input) + endC)
        print(cyan + "MnhCreation : " + endC + "image_mnh_output : " + str(image_mnh_output) + endC)
        print(cyan + "MnhCreation : " + endC + "image_ocs_output : " + str(image_ocs_output) + endC)
        print(cyan + "MnhCreation : " + endC + "automatic : " + str(automatic) + endC)
        print(cyan + "MnhCreation : " + endC + "bd_road_vector_input_list : " + str(bd_road_vector_input_list) + endC)
        print(cyan + "MnhCreation : " + endC + "bd_road_buff_list : " + str(bd_road_buff_list) + endC)
        print(cyan + "MnhCreation : " + endC + "sql_road_expression_list : " + str(sql_road_expression_list) + endC)
        print(cyan + "MnhCreation : " + endC + "bd_build_vector_input_list : " + str(bd_build_vector_input_list) + endC)
        print(cyan + "MnhCreation : " + endC + "height_bias : " + str(height_bias) + endC)
        print(cyan + "MnhCreation : " + endC + "threshold_bd_value : " + str(threshold_bd_value) + endC)
        print(cyan + "MnhCreation : " + endC + "threshold_delta_h : " + str(threshold_delta_h) + endC)
        print(cyan + "MnhCreation : " + endC + "mode_interpolation : " + str(mode_interpolation) + endC)
        print(cyan + "MnhCreation : " + endC + "method_interpolation : " + str(method_interpolation) + endC)
        print(cyan + "MnhCreation : " + endC + "interpolation_bco_radius : " + str(interpolation_bco_radius) + endC)
        print(cyan + "MnhCreation : " + endC + "simplify_vector_param : " + str(simplify_vector_param) + endC)
        print(cyan + "MnhCreation : " + endC + "year : " + str(year) + endC)
        print(cyan + "MnhCreation : " + endC + "zone : " + str(zone) + endC)
        print(cyan + "MnhCreation : " + endC + "keep_mnt_mns : " + str(keep_mnt_mns) + endC)
        print(cyan + "MnhCreation : " + endC + "epsg : " + str(epsg) + endC)
        print(cyan + "MnhCreation : " + endC + "no_data_value : " + str(no_data_value) + endC)
        print(cyan + "MnhCreation : " + endC + "ram_otb : " + str(ram_otb) + endC)
        print(cyan + "MnhCreation : " + endC + "nb_cpus : " + str(nb_cpus) + endC)
        print(cyan + "MnhCreation : " + endC + "format_raster : " + str(format_raster) + endC)
        print(cyan + "MnhCreation : " + endC + "format_vector : " + str(format_vector) + endC)
        print(cyan + "MnhCreation : " + endC + "extension_raster : " + str(extension_raster) + endC)
        print(cyan + "MnhCreation : " + endC + "extension_vector : " + str(extension_vector) + endC)
        print(cyan + "MnhCreation : " + endC + "path_time_log : " + str(path_time_log) + endC)
        print(cyan + "MnhCreation : " + endC + "save_results_inter : " + str(save_results_intermediate) + endC)
        print(cyan + "MnhCreation : " + endC + "overwrite : " + str(overwrite) + endC)
        print(cyan + "MnhCreation : " + endC + "debug : " + str(debug) + endC)

    # EXECUTION DE LA FONCTION
    # Si les dossiers de sortie n'existent pas, on les crées
    repertory_output = os.path.dirname(image_mnh_output)
    if not os.path.isdir(repertory_output):
        os.makedirs(repertory_output)

    # Cas création MNH à partir de nuages de points LiDAR HD
    if lhd_directory_list != []:
        createMnhFromLidarHd(vector_emprise_input, image_reference_input, lhd_directory_list, image_mnh_output, image_ocs_output, keep_mnt_mns, nb_cpus, path_time_log, save_results_intermediate, overwrite)
    # Cas création MNH à partir de données MNS Correl et RGE ALTI 1M
    elif os.path.isdir(image_mns_input) and os.path.isdir(image_mnt_input):
        createMnhFromMnsCorrel(vector_emprise_input, image_mnh_output, image_reference_input, image_mnt_input, image_mns_input, year, zone, keep_mnt_mns, nb_cpus, path_time_log, save_results_intermediate, overwrite)
    # Cas classique (MNT et MNS existent déjà en fichiers raster)
    else:
        createMnh(vector_emprise_input, image_mns_input, image_mnt_input, image_threshold_input, image_mnh_output, automatic, bd_road_vector_input_list, bd_road_buff_list, sql_road_expression_list, bd_build_vector_input_list, height_bias, threshold_bd_value, threshold_delta_h, mode_interpolation, method_interpolation, interpolation_bco_radius, simplify_vector_param, epsg, no_data_value, ram_otb, path_time_log, format_raster, format_vector, extension_raster, extension_vector, save_results_intermediate, overwrite)

if __name__ == '__main__':
  main(gui=False)

